/**
 * AI-Orb — Zero-dependency WebGL1 + Canvas2D fallback Living Orb renderer.
 * Vendored from https://github.com/weeeha/AI-Orb (src/shader.ts, src/palettes.ts, src/renderer.ts).
 *
 * MIT License
 * Copyright (c) 2026 Nick Vyhouski
 * See ./LICENSE for full license text.
 */

export const VERTEX_SHADER = /* glsl */ `
attribute vec2 aPos;
varying vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}
`;

export const FRAGMENT_SHADER = /* glsl */ `
precision highp float;

varying vec2 vUv;

uniform float uTime;    // wall clock, for grain
uniform float uFlow;    // accumulated interior time, accelerated by output level
uniform float uRing;    // accumulated ring phase, advanced by input level
uniform int   uFinish;  // 0 ink · 1 pearl · 2 vessel · 3 aurora · 4 plasma
uniform int   uState;   // 0 idle · 1 listening · 2 thinking · 3 speaking
uniform float uDark;    // 0 light field, 1 dark field
uniform float uIn;      // 0-1 microphone level
uniform float uOut;     // 0-1 agent speech level
uniform float uGrain;
uniform float uSeed;
uniform float uDetail;  // 0 at avatar sizes, 1 at hero sizes
uniform float uScale;   // visual radius scale inside canvas (default 1.0)
uniform vec3  uC1;
uniform vec3  uC2;
uniform vec3  uC3;
uniform vec3  uBody;
uniform vec2  uPointer;
uniform float uPtr;
uniform sampler2D uNoiseTex;

const float PI  = 3.141592653589793;
const float TAU = 6.283185307179586;

float hash21(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

float noise2(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash21(i), b = hash21(i + vec2(1.0, 0.0));
  float c = hash21(i + vec2(0.0, 1.0)), d = hash21(i + vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbm(vec2 p) {
  float v = 0.0, a = 0.5;
  mat2 rot = mat2(0.8776, 0.4794, -0.4794, 0.8776);
  for (int i = 0; i < 5; i++) {
    v += a * noise2(p);
    p = rot * p * 2.02 + vec2(37.1, 11.7);
    a *= 0.5;
  }
  return v;
}

float fbm4(vec2 p) {
  float v = 0.0, a = 0.5;
  mat2 rot = mat2(0.8776, 0.4794, -0.4794, 0.8776);
  for (int i = 0; i < 4; i++) {
    v += a * noise2(p);
    p = rot * p * 2.05 + vec2(31.7, 17.3);
    a *= 0.5;
  }
  return v;
}

vec3 ramp(float t) {
  t = clamp(t, 0.0, 1.0);
  return t < 0.5 ? mix(uC1, uC2, t * 2.0) : mix(uC2, uC3, (t - 0.5) * 2.0);
}

void main() {
  // Output swells the orb, input contracts it very slightly. Budget is +-2% (P2).
  float grow = 1.0 + 0.020 * uOut - 0.008 * uIn;
  float effScale = max(0.25, uScale);
  vec2 p = (vUv - 0.5) * 2.0 / (grow * effScale);
  float r = length(p);
  if (r > 1.02) {
    gl_FragColor = vec4(0.0);
    return;
  }

  float seed = uSeed * 13.77;
  float fl = uFlow + seed;

  float bulge = sqrt(max(1.0 - min(dot(p, p), 1.0), 0.0));
  vec3 n = vec3(p, bulge);

  vec2 sp = p / (bulge * 0.55 + 1.0);
  vec2 sv = vec2(seed, seed * 0.73);

  float warp = 1.0 + 1.15 * uOut;
  vec3 col = vec3(0.0);
  float alpha = 1.0 - smoothstep(0.990, 1.000, r);

  // ---- INK: one pigmented medium, domain-warped -----------------------------
  if (uFinish == 0) {
    vec2 q = vec2(fbm(sp * 1.9 + sv + fl * 0.05), fbm(sp * 1.9 + sv + vec2(5.2, 1.3) - fl * 0.04));
    vec2 w = vec2(
      fbm(sp * 1.9 + sv + q * (2.1 * warp) + vec2(1.7, 9.2) + fl * 0.034),
      fbm(sp * 1.9 + sv + q * (2.1 * warp) + vec2(8.3, 2.8) - fl * 0.027)
    );
    float f = fbm(sp * 2.2 + sv + w * (1.6 * warp));
    col = ramp(f * 1.5 - 0.18);
    col *= 0.72 + 0.5 * bulge;
    col += pow(1.0 - bulge, 3.5) * 0.1;
    col *= 1.0 + 0.22 * uOut;
  }

  // ---- PEARL: opaque pale body, colour in an equatorial band ----------------
  else if (uFinish == 1) {
    float wob = fbm(sp * 1.5 + sv + fl * 0.07);
    float wave = 0.17 * sin(sp.x * 1.9 + fl * 0.36) + 0.14 * (wob - 0.5);
    float width = 0.40 + 0.16 * uOut;
    float band = smoothstep(width, 0.02, abs(sp.y - wave));

    col = mix(uBody, ramp(sp.x * 0.5 + 0.5 + 0.12 * (wob - 0.5)), band * (0.80 + 0.16 * uOut));

    float striate = 0.5 + 0.5 * sin(sp.x * 40.0 + wob * 11.0 + fl * 0.24);
    col *= 1.0 - 0.045 * striate * band * uDetail;
    col *= 0.80 + 0.34 * bulge;

    vec3 L = normalize(vec3(-0.42, 0.58, 0.70));
    col += vec3(1.0) * pow(max(dot(normalize(n), L), 0.0), 34.0) * 0.85;
    col += vec3(0.9, 0.93, 1.0) * pow(1.0 - bulge, 6.0) * 0.28;
  }

  // ---- VESSEL: fixed shell, contents that drift and merge -------------------
  else if (uFinish == 2) {
    vec3 acc = vec3(0.0);
    float field = 0.0;
    float spread = 0.26 + 0.16 * uOut + 0.04 * sin(fl * 0.3);
    float mass = 0.150 + 0.055 * uOut;

    for (int i = 0; i < 3; i++) {
      float fi = float(i);
      float orbit = spread + 0.05 * sin(fl * 0.37 + fi * 1.7);
      vec2 c = vec2(cos(fl * 0.42 + fi * 2.094), sin(fl * 0.35 + fi * 2.094)) * orbit;
      float w = mass / (dot(p - c, p - c) + 0.034);
      vec3 lc = fi < 0.5 ? uC1 : (fi < 1.5 ? uC2 : uC3);
      field += w;
      acc += w * lc;
    }

    vec3 inner = acc / max(field, 0.0001);
    float body = smoothstep(0.80, 2.10, field);
    col = mix(uBody, inner, body * 0.96);

    float rim = smoothstep(0.72, 0.99, r) * smoothstep(1.0, 0.88, r);
    col += mix(vec3(0.55, 0.76, 0.94), vec3(0.52, 0.84, 1.0), uDark) * rim * (0.26 + 0.38 * uDark);
    col += vec3(1.0) * pow(1.0 - bulge, 8.0) * 0.14;

    vec3 L2 = normalize(vec3(-0.40, 0.60, 0.69));
    col += vec3(1.0) * pow(max(dot(normalize(n), L2), 0.0), 46.0) * 0.45;
  }

  // ---- AURORA: deep 3D shell, high-frequency interior flow, narrow 360 rim ----
  else if (uFinish == 3) {
    vec3 norm = normalize(n);
    vec3 L = normalize(vec3(-0.38, 0.52, 0.76));
    float ndotl = max(dot(norm, L), 0.0);

    // 3D sphere shading + subtle top-left specular highlight
    float shade = 0.48 + 0.52 * pow(bulge, 0.72) + 0.14 * ndotl;
    col = uBody * shade;

    // Dual-frequency prebaked seamless noise texture lookup (zero heavy ALU per pixel)
    vec4 w = texture2D(uNoiseTex, sp * 0.42 + sv * 0.03 + vec2(fl * 0.018, -fl * 0.014));
    vec4 nA = texture2D(uNoiseTex, sp * 0.54 + (w.rg - 0.5) * 0.34 + vec2(fl * 0.012, fl * 0.009));
    vec4 nB = texture2D(uNoiseTex, sp * 1.18 - (w.gb - 0.5) * 0.26 - vec2(fl * 0.020, -fl * 0.015));
    float macro = nA.r * 0.65 + nA.g * 0.35;
    float micro = nB.g * 0.45 + nB.b * 0.55;
    float fil = smoothstep(0.32, 0.78, micro) * 0.58 + smoothstep(0.26, 0.78, macro) * 0.52;

    // Interior mask suppresses 3/9 o'clock edge hot-spots while preserving 3D core depth
    float interiorMask = smoothstep(0.93, 0.52, r) * (0.28 + 0.72 * bulge);
    vec3 auraCol = ramp(macro * 0.68 + micro * 0.34 + 0.12 * sp.x);
    col += auraCol * fil * interiorMask * (0.92 + 0.36 * uOut);

    // Crisp specular highlight on upper-left quadrant
    float spec = pow(ndotl, 32.0) * smoothstep(0.92, 0.35, r);
    col += mix(uC3, vec3(0.92, 0.98, 1.0), 0.65) * spec * 0.32;

    // 360-degree continuous narrow rim with sharp inner/outer boundaries
    float rimOuter = smoothstep(0.942, 0.974, r) * smoothstep(0.998, 0.980, r);
    float rimInner = smoothstep(0.892, 0.922, r) * smoothstep(0.942, 0.924, r);
    float rimLight = 0.78 + 0.22 * ndotl;
    vec3 rimCol = mix(uC2, vec3(0.84, 0.96, 1.0), 0.45);
    col += rimCol * rimOuter * rimLight * (0.88 + 0.22 * uOut);
    col += uC1 * rimInner * rimLight * 0.32;
    col += uC1 * pow(1.0 - bulge, 5.5) * 0.14;
  }

  // ---- PLASMA: filaments from a core to the glass ---------------------------
  else {
    float a = atan(p.y, p.x);
    float haze = pow(max(1.0 - r, 0.0), 1.35);
    col = mix(uBody, uC1, haze * 0.92);
    col *= 0.50 + 0.72 * bulge;

    float pAng = atan(uPointer.y, uPointer.x);
    float bolts = 0.0;
    float contact = 0.0;

    for (int i = 0; i < 9; i++) {
      float fi = float(i);
      float s = fi * 17.31 + 3.7 + seed;
      float phase = fi * (TAU / 9.0) + (fbm(vec2(s, fl * 0.09)) - 0.5) * 2.6;

      float pull = uPtr * (0.42 + 0.46 * fract(fi * 0.37));
      float dd = mod(pAng - phase + PI, TAU) - PI;
      phase += dd * pull;

      float slow = (fbm(vec2(s * 0.61 + r * 1.35, fl * 0.40)) - 0.5) * 1.55;
      float fine = (fbm(vec2(s * 1.9 + r * 3.1, fl * 0.62)) - 0.5) * 0.42;
      float wander = (slow + fine) * pow(r, 1.15) * (1.0 - 0.42 * uPtr);

      float d = mod(a - phase - wander + PI, TAU) - PI;
      float arc = abs(d) * max(r, 0.05);
      float width = (0.007 + 0.020 * r) * mix(2.1, 1.0, uDetail);
      float line = smoothstep(width, 0.0, arc);
      float halo = smoothstep(width * 4.5, 0.0, arc) * 0.30;

      float span = 0.80 + 0.20 * fract(s * 0.113) + 0.20 * uIn;
      line *= smoothstep(0.10, 0.28, r) * smoothstep(span + 0.22, span - 0.12, r);
      halo *= smoothstep(0.10, 0.34, r) * smoothstep(span + 0.24, span - 0.14, r);

      float flick = 0.35 + 0.65 * fbm(vec2(s, fl * 2.6));
      line *= flick;
      halo *= flick;

      bolts += line + halo;
      contact += line * smoothstep(span - 0.26, span + 0.04, r);
    }

    bolts = clamp(bolts * (1.0 + 1.05 * uOut), 0.0, 1.8);
    contact = clamp(contact, 0.0, 1.5);

    col += uC3 * bolts * (0.82 + 0.38 * uOut);
    col += mix(uC2, uC3, 0.4) * contact * (0.50 + 2.4 * uIn);

    float coreR = 0.13 + 0.040 * uOut;
    float core = smoothstep(coreR, 0.0, r);
    col += uC2 * pow(smoothstep(0.34, 0.0, r), 2.0) * (0.55 + 0.35 * uOut);
    col += mix(uC2, vec3(1.0, 0.97, 1.0), core) * core * 1.30;

    float grim = smoothstep(0.84, 0.995, r) * smoothstep(1.0, 0.92, r);
    col += mix(uC1, uC2, 0.5) * grim * (0.55 + 0.9 * uIn);
  }

  // ---- Thinking: an orbiting sweep, distinct in form from either voice (P8) --
  if (uState == 2) {
    float ang = atan(p.y, p.x);
    float sweep = 0.5 + 0.5 * cos(ang - fl * 1.5);
    col += mix(uC2, uC3, 0.5) * pow(sweep, 7.0) * 0.40 * smoothstep(0.05, 0.85, r);
  }

  // ---- Input lives on the boundary, never in the body (P10) -----------------
  if (uIn > 0.004 && uFinish != 4) {
    float pd = fract(r * 1.35 - uRing);
    float pulse = smoothstep(0.0, 0.30, pd) - smoothstep(0.30, 0.62, pd);
    vec3 pc = mix(uC3, vec3(0.42, 0.92, 0.99), 0.35 + 0.3 * uDark);
    col += pc * pulse * uIn * 1.15 * smoothstep(0.10, 0.95, r);
    float rim2 = smoothstep(0.74, 0.995, r) * smoothstep(1.0, 0.90, r);
    col += pc * rim2 * uIn * 1.5;
  }

  // ---- Grain + +-1/255 triangular screen-space dithering: defeats banding ----
  float g = hash21(vUv * 780.0 + fract(uTime) * 91.0);
  col *= 1.0 - uGrain * uDetail * (g - 0.5) * 2.0;

  float d1 = hash21(gl_FragCoord.xy + fract(uTime) * 17.0);
  float d2 = hash21(gl_FragCoord.xy * 1.37 + vec2(31.7, 17.3) + fract(uTime) * 29.0);
  col += vec3((d1 + d2 - 1.0) / 255.0);

  gl_FragColor = vec4(clamp(col, 0.0, 1.0) * alpha, alpha);
}
`;

export const AURORA_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

varying vec2 vUv;

uniform float uTime;
uniform float uFlow;
uniform float uRing;
uniform int   uFinish;
uniform int   uState;
uniform float uDark;
uniform float uIn;
uniform float uOut;
uniform float uGrain;
uniform float uSeed;
uniform float uDetail;
uniform float uScale;
uniform vec3  uC1;
uniform vec3  uC2;
uniform vec3  uC3;
uniform vec3  uBody;
uniform vec2  uPointer;
uniform float uPtr;
uniform sampler2D uNoiseTex;

float hash21(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

vec3 ramp(float t) {
  t = clamp(t, 0.0, 1.0);
  return t < 0.5 ? mix(uC1, uC2, t * 2.0) : mix(uC2, uC3, (t - 0.5) * 2.0);
}

void main() {
  float grow = 1.0 + 0.020 * uOut - 0.008 * uIn;
  float effScale = max(0.25, uScale);
  vec2 p = (vUv - 0.5) * 2.0 / (grow * effScale);
  float r = length(p);
  if (r > 1.02) {
    gl_FragColor = vec4(0.0);
    return;
  }

  float seed = uSeed * 13.77;
  float fl = uFlow + seed;
  float bulge = sqrt(max(1.0 - min(dot(p, p), 1.0), 0.0));
  vec3 n = vec3(p, bulge);
  vec2 sp = p / (bulge * 0.55 + 1.0);
  vec2 sv = vec2(seed, seed * 0.73);
  float alpha = 1.0 - smoothstep(0.990, 1.000, r);

  vec3 norm = normalize(n);
  vec3 L = normalize(vec3(-0.38, 0.52, 0.76));
  float ndotl = max(dot(norm, L), 0.0);

  float shade = 0.48 + 0.52 * pow(bulge, 0.72) + 0.14 * ndotl;
  vec3 col = uBody * shade;

  vec4 w = texture2D(uNoiseTex, sp * 0.42 + sv * 0.03 + vec2(fl * 0.018, -fl * 0.014));
  vec4 nA = texture2D(uNoiseTex, sp * 0.54 + (w.rg - 0.5) * 0.34 + vec2(fl * 0.012, fl * 0.009));
  vec4 nB = texture2D(uNoiseTex, sp * 1.18 - (w.gb - 0.5) * 0.26 - vec2(fl * 0.020, -fl * 0.015));
  float macro = nA.r * 0.65 + nA.g * 0.35;
  float micro = nB.g * 0.45 + nB.b * 0.55;
  float fil = smoothstep(0.32, 0.78, micro) * 0.58 + smoothstep(0.26, 0.78, macro) * 0.52;

  float interiorMask = smoothstep(0.93, 0.52, r) * (0.28 + 0.72 * bulge);
  vec3 auraCol = ramp(macro * 0.68 + micro * 0.34 + 0.12 * sp.x);
  col += auraCol * fil * interiorMask * (0.92 + 0.36 * uOut);

  float spec = pow(ndotl, 32.0) * smoothstep(0.92, 0.35, r);
  col += mix(uC3, vec3(0.92, 0.98, 1.0), 0.65) * spec * 0.32;

  float rimOuter = smoothstep(0.942, 0.974, r) * smoothstep(0.998, 0.980, r);
  float rimInner = smoothstep(0.892, 0.922, r) * smoothstep(0.942, 0.924, r);
  float rimLight = 0.78 + 0.22 * ndotl;
  vec3 rimCol = mix(uC2, vec3(0.84, 0.96, 1.0), 0.45);
  col += rimCol * rimOuter * rimLight * (0.88 + 0.22 * uOut);
  col += uC1 * rimInner * rimLight * 0.32;
  col += uC1 * pow(1.0 - bulge, 5.5) * 0.14;

  if (uState == 2) {
    float ang = atan(p.y, p.x);
    float sweep = 0.5 + 0.5 * cos(ang - fl * 1.5);
    col += mix(uC2, uC3, 0.5) * pow(sweep, 7.0) * 0.40 * smoothstep(0.05, 0.85, r);
  }

  if (uIn > 0.004) {
    float pd = fract(r * 1.35 - uRing);
    float pulse = smoothstep(0.0, 0.30, pd) - smoothstep(0.30, 0.62, pd);
    vec3 pc = mix(uC3, vec3(0.42, 0.92, 0.99), 0.35 + 0.3 * uDark);
    col += pc * pulse * uIn * 1.15 * smoothstep(0.10, 0.95, r);
    float rim2 = smoothstep(0.74, 0.995, r) * smoothstep(1.0, 0.90, r);
    col += pc * rim2 * uIn * 1.5;
  }

  float g = hash21(vUv * 780.0 + fract(uTime) * 91.0);
  col *= 1.0 - uGrain * uDetail * (g - 0.5) * 2.0;

  float d1 = hash21(gl_FragCoord.xy + fract(uTime) * 17.0);
  float d2 = hash21(gl_FragCoord.xy * 1.37 + vec2(31.7, 17.3) + fract(uTime) * 29.0);
  col += vec3((d1 + d2 - 1.0) / 255.0);

  gl_FragColor = vec4(clamp(col, 0.0, 1.0) * alpha, alpha);
}
`;

export const FINISH_INDEX = {
  ink: 0,
  pearl: 1,
  vessel: 2,
  aurora: 3,
  plasma: 4,
};

export const STATE_INDEX = {
  idle: 0,
  listening: 1,
  thinking: 2,
  speaking: 3,
};

export const orbPalettes = {
  ember: {
    light: { stops: ["#d92a0f", "#f7781f", "#ffd48c"], body: "#f4f0ee" },
    dark: { stops: ["#ff5a1f", "#ff9d3d", "#ffe0a8"], body: "#0a0708" },
  },
  iris: {
    light: { stops: ["#fa9ec7", "#dbbcf2", "#8ac9fa"], body: "#f6f4f7" },
    dark: { stops: ["#2a85f5", "#59d4fc", "#9e6bfa"], body: "#07080e" },
  },
  moss: {
    light: { stops: ["#1f8f6b", "#5cc79a", "#c9edd8"], body: "#eef3f0" },
    dark: { stops: ["#1fbd86", "#67e8b4", "#c2f5dd"], body: "#050b09" },
  },
  porcelain: {
    light: { stops: ["#b8c2cf", "#d9e0e8", "#f4f7fa"], body: "#f7f8fa" },
    dark: { stops: ["#6d7f96", "#a9bccf", "#e2ecf5"], body: "#080a0d" },
  },
  spectrum: {
    light: { stops: ["#2f8ff0", "#f0972a", "#8b5cf6"], body: "#f5f6f8" },
    dark: { stops: ["#3ba0ff", "#ffab3d", "#a077ff"], body: "#070910" },
  },
  discharge: {
    light: { stops: ["#2b3ecc", "#6f8dff", "#e6ecff"], body: "#eef0f7" },
    dark: { stops: ["#1b2fd6", "#7d97ff", "#f0f2ff"], body: "#04060f" },
  },
};

/** ArkBrain dark cockpit semantic state palettes (4 states, cyan/blue/mint, zero gold). */
export const arkBrainPalettes = {
  idle: {
    stops: ["#1d4ed8", "#38bdf8", "#a7f3d0"],
    body: "#050e1c",
  },
  listening: {
    stops: ["#0284c7", "#38bdf8", "#e0f2fe"],
    body: "#051020",
  },
  thinking: {
    stops: ["#3b82f6", "#60a5fa", "#a78bfa"],
    body: "#080d20",
  },
  speaking: {
    stops: ["#0d9488", "#34d399", "#7dd3fc"],
    body: "#06131c",
  },
};

const FINISH_DEFAULT_PALETTE = {
  ink: "ember",
  pearl: "iris",
  vessel: "spectrum",
  aurora: "iris",
  plasma: "discharge",
};

export const defaultPaletteFor = (finish) =>
  FINISH_DEFAULT_PALETTE[finish] ?? "ember";

const UNIFORMS = [
  "uTime", "uFlow", "uRing", "uFinish", "uState", "uDark", "uIn", "uOut",
  "uGrain", "uSeed", "uDetail", "uScale", "uC1", "uC2", "uC3", "uBody", "uPointer", "uPtr", "uNoiseTex",
];

function buildSeamlessNoiseRGBA(size = 256) {
  const hashInt = (x, y, seed) => {
    let n = (Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(seed, 1442695041)) | 0;
    n = Math.imul(n ^ (n >>> 13), 1274126177);
    return ((n ^ (n >>> 16)) >>> 0) / 4294967295;
  };
  const periodicValue = (px, py, freq, seed) => {
    const fx = (px * freq) / size;
    const fy = (py * freq) / size;
    const ix = Math.floor(fx);
    const iy = Math.floor(fy);
    const tx = fx - ix;
    const ty = fy - iy;
    const ux = tx * tx * (3 - 2 * tx);
    const uy = ty * ty * (3 - 2 * ty);
    const x0 = ((ix % freq) + freq) % freq;
    const y0 = ((iy % freq) + freq) % freq;
    const x1 = (x0 + 1) % freq;
    const y1 = (y0 + 1) % freq;
    const a = hashInt(x0, y0, seed);
    const b = hashInt(x1, y0, seed);
    const c = hashInt(x0, y1, seed);
    const d = hashInt(x1, y1, seed);
    return (a + (b - a) * ux) + ((c + (d - c) * ux) - (a + (b - a) * ux)) * uy;
  };
  const data = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const idx = (y * size + x) * 4;
      const r = 0.66 * periodicValue(x, y, 8, 11) + 0.34 * periodicValue(x, y, 16, 23);
      const g = 0.64 * periodicValue(x, y, 16, 37) + 0.36 * periodicValue(x, y, 32, 53);
      const b = 0.62 * periodicValue(x, y, 32, 71) + 0.38 * periodicValue(x, y, 64, 97);
      const a = hashInt(x, y, 131);
      data[idx] = Math.round(r * 255);
      data[idx + 1] = Math.round(g * 255);
      data[idx + 2] = Math.round(b * 255);
      data[idx + 3] = Math.round(a * 255);
    }
  }
  return data;
}

const DPR_CAP = 2;

function parseColor(input) {
  const hex = String(input || "#808080").trim();
  const short = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/i.exec(hex);
  if (short) {
    return [
      parseInt(short[1] + short[1], 16) / 255,
      parseInt(short[2] + short[2], 16) / 255,
      parseInt(short[3] + short[3], 16) / 255,
    ];
  }
  const long = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (long) {
    return [
      parseInt(long[1], 16) / 255,
      parseInt(long[2], 16) / 255,
      parseInt(long[3], 16) / 255,
    ];
  }
  if (typeof document !== "undefined") {
    const c = document.createElement("canvas");
    c.width = c.height = 1;
    const ctx = c.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#808080";
      ctx.fillStyle = hex;
      ctx.fillRect(0, 0, 1, 1);
      const d = ctx.getImageData(0, 0, 1, 1).data;
      return [d[0] / 255, d[1] / 255, d[2] / 255];
    }
  }
  return [0.5, 0.5, 0.5];
}

function readHook(source) {
  return typeof source === "function" ? source() : 0;
}

function clamp01(v) {
  return Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0;
}

export class OrbRenderer {
  constructor(canvas, config, hooks = {}) {
    this.canvas = canvas;
    this.config = {
      finish: "aurora",
      field: "dark",
      colors: arkBrainPalettes.idle,
      state: "idle",
      grain: 0.045,
      seed: 1.7,
      speed: 0.85,
      scale: 1.0,
      still: false,
      manualLoop: false,
      ...config,
    };
    this.hooks = hooks;

    this.gl = null;
    this.ctx2d = null;
    this.program = null;
    this.loc = {};
    this.mode = "none";
    this.supported = false;
    this.isSoftwareRenderer = false;

    this.raf = 0;
    this.running = false;
    this.visible = true;
    this.lastTs = null;
    this.startTs = null;

    this.flow = 0;
    this.ring = 0;
    this.inLevel = 0;
    this.outLevel = 0;

    this.pointer = { x: 0.7, y: 0.5, on: 0, target: 0 };
    this.detail = 1;
    this.drawCount = 0;
    this.drawCallsPerFrame = 0;
    this.lastDrawPerfMs = 0;

    this.resizeObserver = null;
    this.intersectionObserver = null;
    this.parsedCache = new Map();

    this.onContextLost = (event) => {
      event.preventDefault();
      this.stop();
    };

    this.onContextRestored = () => {
      if (this.buildWebGL()) {
        this.mode = "webgl";
        this.supported = true;
        this.drawCallsPerFrame = 1;
        if (!this.config.manualLoop) this.start();
      }
    };

    const gl = this.tryInitWebGL();
    if (gl) {
      this.gl = gl;
      if (this.buildWebGL()) {
        this.mode = "webgl";
        this.supported = true;
        this.drawCallsPerFrame = 1;
        this.detectSoftwareRenderer();
        canvas.addEventListener("webglcontextlost", this.onContextLost);
        canvas.addEventListener("webglcontextrestored", this.onContextRestored);
        this.observe();
        return;
      }
    }

    // Graceful Canvas2D fallback when WebGL is unavailable or disabled.
    const ctx2d = canvas.getContext("2d");
    if (ctx2d) {
      this.ctx2d = ctx2d;
      this.mode = "canvas2d";
      this.supported = true;
      this.drawCallsPerFrame = 1;
      this.observe();
    }
  }

  tryInitWebGL() {
    try {
      const opts = { alpha: true, premultipliedAlpha: true, antialias: false };
      return (
        this.canvas.getContext("webgl", opts)
        || this.canvas.getContext("experimental-webgl", opts)
      );
    } catch {
      return null;
    }
  }

  detectSoftwareRenderer() {
    const gl = this.gl;
    if (!gl) return;
    try {
      let rendererStr = String(gl.getParameter(gl.RENDERER) || "");
      const dbg = gl.getExtension("WEBGL_debug_renderer_info");
      if (dbg) {
        rendererStr += " " + String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "");
      }
      this.isSoftwareRenderer = /swiftshader|llvmpipe|software|microsoft basic render/i.test(rendererStr);
    } catch {
      this.isSoftwareRenderer = false;
    }
  }

  getColorRGB(cssColor) {
    if (!this.parsedCache.has(cssColor)) {
      this.parsedCache.set(cssColor, parseColor(cssColor));
    }
    return this.parsedCache.get(cssColor);
  }

  buildWebGL() {
    const gl = this.gl;
    if (!gl) return false;
    if (this.noiseTex) {
      gl.deleteTexture(this.noiseTex);
      this.noiseTex = null;
    }
    if (this.program) {
      gl.deleteProgram(this.program);
      this.program = null;
    }
    const useAurora = this.config.finish === "aurora";
    const fsSource = useAurora ? AURORA_FRAGMENT_SHADER : FRAGMENT_SHADER;
    this.activeFinishShader = useAurora ? "aurora" : "uber";
    const vs = this.compile(gl.VERTEX_SHADER, VERTEX_SHADER);
    const fs = this.compile(gl.FRAGMENT_SHADER, fsSource);
    if (!vs || !fs) return false;

    const program = gl.createProgram();
    if (!program) return false;
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);

    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      console.error("[AI-Orb] link failed:", gl.getProgramInfoLog(program));
      return false;
    }

    gl.useProgram(program);
    this.program = program;

    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const attr = gl.getAttribLocation(program, "aPos");
    gl.enableVertexAttribArray(attr);
    gl.vertexAttribPointer(attr, 2, gl.FLOAT, false, 0, 0);

    for (const name of UNIFORMS) {
      this.loc[name] = gl.getUniformLocation(program, name);
    }

    const noiseData = buildSeamlessNoiseRGBA(256);
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 256, 0, gl.RGBA, gl.UNSIGNED_BYTE, noiseData);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    this.noiseTex = tex;

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    return true;
  }

  compile(type, source) {
    const gl = this.gl;
    if (!gl) return null;
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      console.error("[AI-Orb] shader compile failed:", gl.getShaderInfoLog(shader));
      gl.deleteShader(shader);
      return null;
    }
    return shader;
  }

  observe() {
    if (typeof ResizeObserver !== "undefined") {
      this.resizeObserver = new ResizeObserver(() => this.resize());
      this.resizeObserver.observe(this.canvas);
    }
    if (typeof IntersectionObserver !== "undefined") {
      this.intersectionObserver = new IntersectionObserver(
        (entries) => {
          this.visible = entries[0].isIntersecting;
        },
        { rootMargin: "120px" },
      );
      this.intersectionObserver.observe(this.canvas);
    }
  }

  resize() {
    if (this.mode === "none") return;
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;

    this.detail = Math.min(1, Math.max(0, (Math.min(rect.width, rect.height) - 28) / 68));
    const dpr = Math.min(window.devicePixelRatio || 1, DPR_CAP);
    const minCap = Number.isFinite(this.config.minBackingPx) ? this.config.minBackingPx : 1200;
    const maxCap = Number.isFinite(this.config.maxBackingPx) ? this.config.maxBackingPx : 1600;

    let w = Math.max(1, Math.round(rect.width * dpr));
    let h = Math.max(1, Math.round(rect.height * dpr));
    const minSide = Math.min(w, h);
    if (minCap > 0 && minSide < minCap) {
      const kUp = minCap / minSide;
      w = Math.round(w * kUp);
      h = Math.round(h * kUp);
    }
    const maxSide = Math.max(w, h);
    if (maxCap < Infinity && maxSide > maxCap) {
      const kDown = maxCap / maxSide;
      w = Math.max(minCap || 1, Math.round(w * kDown));
      h = Math.max(minCap || 1, Math.round(h * kDown));
    }

    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
      if (this.gl) {
        this.gl.viewport(0, 0, w, h);
      }
    }
  }

  update(next) {
    const prevFinish = this.config.finish;
    this.config = { ...this.config, ...next };
    const wantAurora = this.config.finish === "aurora";
    if (this.mode === "webgl" && next && "finish" in next && next.finish !== prevFinish) {
      if ((wantAurora && this.activeFinishShader !== "aurora") || (!wantAurora && this.activeFinishShader !== "uber")) {
        this.buildWebGL();
      }
    }
  }

  setHooks(hooks) {
    this.hooks = hooks || {};
  }

  setPointer(x, y, active) {
    if (active) {
      const len = Math.hypot(x, y) || 1;
      this.pointer.x = x / len;
      this.pointer.y = y / len;
    }
    this.pointer.target = active ? 1 : 0;
  }

  start() {
    if (!this.supported || this.running || this.config.manualLoop) return;
    this.running = true;
    this.lastTs = null;
    this.startTs = null;
    const tick = (ts) => {
      if (!this.running) return;
      this.step(ts, { draw: true });
      if (this.config.still) {
        this.running = false;
        return;
      }
      this.raf = requestAnimationFrame(tick);
    };
    this.raf = requestAnimationFrame(tick);
  }

  stop() {
    this.running = false;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  renderStill(atSeconds = 6) {
    if (!this.supported) return;
    this.resize();
    this.draw(atSeconds, atSeconds, 0, 0, 0);
  }

  step(ts, { draw = true } = {}) {
    if (!this.supported) return;
    if (this.startTs === null) {
      this.startTs = ts;
      this.lastTs = ts;
    }
    const t = (ts - this.startTs) / 1000;
    const dt = Math.min(Math.max(0, (ts - (this.lastTs ?? ts)) / 1000), 0.05);
    this.lastTs = ts;

    const rawIn = clamp01(readHook(this.hooks.getInputLevel));
    const rawOut = clamp01(readHook(this.hooks.getOutputLevel));

    const k = Math.min(1, dt * 11);
    this.inLevel += (rawIn - this.inLevel) * k;
    this.outLevel += (rawOut - this.outLevel) * k;

    this.flow += dt * this.config.speed * (1 + this.outLevel * 3.2);
    this.ring += dt * (0.42 + this.inLevel * 0.5);
    this.pointer.on += (this.pointer.target - this.pointer.on) * Math.min(1, dt * 5);

    if (!draw || !this.visible) return;
    this.resize();
    this.draw(t, this.flow, this.ring, this.inLevel, this.outLevel);
  }

  draw(time, flow, ring, input, output) {
    if (this.mode === "webgl") {
      this.drawWebGL(time, flow, ring, input, output);
    } else if (this.mode === "canvas2d") {
      this.drawCanvas2D(time, flow, ring, input, output);
    }
  }

  drawWebGL(time, flow, ring, input, output) {
    const gl = this.gl;
    if (!gl || !this.program) return;

    const { finish, state, colors, field, grain, seed, scale } = this.config;
    const c1 = this.getColorRGB(colors.stops[0]);
    const c2 = this.getColorRGB(colors.stops[1]);
    const c3 = this.getColorRGB(colors.stops[2]);
    const body = this.getColorRGB(colors.body);

    gl.uniform1f(this.loc.uTime, time);
    gl.uniform1f(this.loc.uFlow, flow);
    gl.uniform1f(this.loc.uRing, ring);
    gl.uniform1i(this.loc.uFinish, FINISH_INDEX[finish] ?? 3);
    gl.uniform1i(this.loc.uState, STATE_INDEX[state] ?? 0);
    gl.uniform1f(this.loc.uDark, field === "dark" ? 1 : 0);
    gl.uniform1f(this.loc.uIn, input);
    gl.uniform1f(this.loc.uOut, output);
    gl.uniform1f(this.loc.uGrain, grain);
    gl.uniform1f(this.loc.uSeed, seed);
    gl.uniform1f(this.loc.uDetail, this.detail);
    gl.uniform1f(this.loc.uScale, Number.isFinite(scale) ? scale : 1.0);
    gl.uniform3f(this.loc.uC1, c1[0], c1[1], c1[2]);
    gl.uniform3f(this.loc.uC2, c2[0], c2[1], c2[2]);
    gl.uniform3f(this.loc.uC3, c3[0], c3[1], c3[2]);
    gl.uniform3f(this.loc.uBody, body[0], body[1], body[2]);
    gl.uniform2f(this.loc.uPointer, this.pointer.x, this.pointer.y);
    gl.uniform1f(this.loc.uPtr, this.pointer.on);
    if (this.noiseTex) {
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.noiseTex);
      gl.uniform1i(this.loc.uNoiseTex, 0);
    }

    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    this.drawCount += 1;
    this.lastDrawPerfMs = performance.now();
  }

  drawCanvas2D(time, flow, ring, input, output) {
    const ctx = this.ctx2d;
    if (!ctx) return;
    const w = this.canvas.width;
    const h = this.canvas.height;
    if (w < 4 || h < 4) return;

    const { colors, state, scale } = this.config;
    const effScale = Math.max(0.25, Number.isFinite(scale) ? scale : 1.0);
    const grow = 1 + 0.02 * output - 0.008 * input;
    const cx = w / 2;
    const cy = h / 2;
    const radius = (Math.min(w, h) * 0.5) * effScale * grow * 0.98;

    ctx.clearRect(0, 0, w, h);
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.clip();

    // Base dark sphere body
    const bodyGrad = ctx.createRadialGradient(cx, cy - radius * 0.15, radius * 0.1, cx, cy, radius);
    bodyGrad.addColorStop(0, colors.stops[0]);
    bodyGrad.addColorStop(0.55, colors.body);
    bodyGrad.addColorStop(1, "#040812");
    ctx.fillStyle = bodyGrad;
    ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);

    // Flowing aurora equatorial wave band
    const shiftX = Math.cos(flow * 0.55) * radius * 0.22;
    const shiftY = Math.sin(flow * 0.42) * radius * 0.18;
    const bandGrad = ctx.createRadialGradient(cx + shiftX, cy + shiftY, radius * 0.05, cx, cy, radius * 0.92);
    bandGrad.addColorStop(0, colors.stops[2]);
    bandGrad.addColorStop(0.45, colors.stops[1]);
    bandGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.globalAlpha = 0.78 + 0.18 * output;
    ctx.fillStyle = bandGrad;
    ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);

    // Thinking sweep arc
    if (state === "thinking") {
      ctx.globalAlpha = 0.72;
      ctx.strokeStyle = colors.stops[2];
      ctx.lineWidth = Math.max(3, radius * 0.06);
      const a0 = flow * 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 0.84, a0, a0 + Math.PI * 0.75);
      ctx.stroke();
    }

    // Listening boundary ring
    if (state === "listening" || input > 0.02) {
      const pulseR = radius * (0.76 + 0.16 * ((ring % 1)));
      ctx.globalAlpha = 0.65;
      ctx.strokeStyle = colors.stops[2];
      ctx.lineWidth = Math.max(2, radius * 0.035);
      ctx.beginPath();
      ctx.arc(cx, cy, pulseR, 0, Math.PI * 2);
      ctx.stroke();
    }

    // Rim specular highlight (narrow 360-degree ring)
    ctx.globalAlpha = 0.88;
    ctx.strokeStyle = colors.stops[1];
    ctx.lineWidth = Math.max(2, radius * 0.018);
    ctx.beginPath();
    ctx.arc(cx, cy, radius - 2, 0, Math.PI * 2);
    ctx.stroke();

    ctx.globalAlpha = 0.35;
    ctx.strokeStyle = colors.stops[0];
    ctx.lineWidth = Math.max(1.5, radius * 0.010);
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 0.92, 0, Math.PI * 2);
    ctx.stroke();

    ctx.restore();
    this.drawCount += 1;
    this.lastDrawPerfMs = performance.now();
  }

  getStats() {
    return {
      mode: this.mode,
      supported: this.supported,
      isSoftwareRenderer: this.isSoftwareRenderer,
      drawCount: this.drawCount,
      drawCallsPerFrame: this.drawCallsPerFrame,
      backingWidth: this.canvas.width,
      backingHeight: this.canvas.height,
    };
  }

  destroy() {
    this.stop();
    this.resizeObserver?.disconnect();
    this.intersectionObserver?.disconnect();
    this.canvas.removeEventListener("webglcontextlost", this.onContextLost);
    this.canvas.removeEventListener("webglcontextrestored", this.onContextRestored);

    if (this.gl && this.noiseTex) {
      this.gl.deleteTexture(this.noiseTex);
    }
    if (this.gl && this.program) {
      this.gl.deleteProgram(this.program);
    }
    this.noiseTex = null;
    this.gl = null;
    this.ctx2d = null;
    this.program = null;
  }
}
