/* SoftRobot Sim - front end (Three.js viewport, docked panels, plots, calibration) */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fmt = (v, d = 2) => (v === null || v === undefined || !isFinite(v)) ? "–" : Number(v).toFixed(d);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const MODE_COLORS = {
  rupture: "#ff5c5c", layer_separation: "#ffa23a", tearing: "#d39a6a", interlayer_shear: "#b18cff",
  debond: "#ff7ad9", tendon_cutting: "#c4c4c4", anchor_pullout: "#d4d65a", corner_layer_separation: "#3fd0d8",
  wall_rupture: "#5aa9ff", wall_layer_separation: "#5fd07a", ballooning: "#f2f2f2", contact: "#9ad0ff",
  self_contact: "#ff9f43",
  actuator: "#8a8a8a",
};
const MAT_COLORS = ["#8fb4e3", "#f0c27a", "#a8d48b", "#d49be6", "#e38f8f"];
const UTIL_STOPS = [[0, "#2f6fb0"], [0.3, "#2aa79b"], [0.55, "#8fd16a"], [0.75, "#f4d03f"], [0.9, "#f39c34"],
                    [1.0, "#e8413c"], [1.5, "#c0279a"]];
const DIV_STOPS = [[-1, "#3b6fd6"], [-0.5, "#7fa6e8"], [0, "#d4d4d4"], [0.5, "#eb9a7f"], [1, "#d8402f"]];

// ====================================================================== state
const S = {
  files: [], mats: [], model: null, sweep: null, frames: [], step: 0, playing: false,
  speed: 4, sel: null, selRegion: null, colorMode: "util", secMode: "stress", section: null,
  toggles: { grid: true, tendon: true, ghost: true, xray: false, axes: true },
  measured: null, calib: null, along: null, compOpen: { desc: false }, busy: false, lastInt: -1,
};

// ====================================================================== colour helpers
function hex2rgb(h) { const n = parseInt(h.slice(1), 16); return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255]; }
const UTIL_RGB = UTIL_STOPS.map(([v, c]) => [v, hex2rgb(c)]);
const DIV_RGB = DIV_STOPS.map(([v, c]) => [v, hex2rgb(c)]);
function ramp(stops, v) {
  if (!isFinite(v)) v = 0;
  if (v <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i++) {
    if (v <= stops[i][0]) {
      const [a, ca] = stops[i - 1], [b, cb] = stops[i], t = (v - a) / (b - a);
      return [ca[0] + (cb[0] - ca[0]) * t, ca[1] + (cb[1] - ca[1]) * t, ca[2] + (cb[2] - ca[2]) * t];
    }
  }
  return stops[stops.length - 1][1];
}
const rgbCss = c => `rgb(${(c[0] * 255) | 0},${(c[1] * 255) | 0},${(c[2] * 255) | 0})`;
const gradCss = (stops, lo, hi) => "linear-gradient(90deg," + stops.map(([v, c]) => `${c} ${((v - lo) / (hi - lo) * 100).toFixed(1)}%`).join(",") + ")";
const modeColor = m => MODE_COLORS[m] || "#aaaaaa";

// ====================================================================== API + jobs
// any request that takes a while (not a background job) shows a moving bar in the status bar
let apiPending = 0, apiTimer = null;
function apiActivity(delta) {
  apiPending += delta;
  if (apiPending > 0 && !apiTimer) {
    apiTimer = setTimeout(() => {
      if (apiPending > 0 && !S.busy) { $("#prog").classList.add("on", "indet"); $("#stMsg").textContent = "Working…"; }
    }, 400);
  } else if (apiPending <= 0) {
    apiPending = 0; clearTimeout(apiTimer); apiTimer = null;
    if (!S.busy) { $("#prog").classList.remove("on", "indet"); $("#stMsg").textContent = "Ready"; }
  }
}
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const quiet = path.startsWith("/api/job") || path.startsWith("/api/ping");
  if (!quiet) apiActivity(+1);
  try {
    const r = await fetch(path, opt);
    const j = await r.json();
    if (j && j.error) throw new Error(j.error);
    return j;
  } finally { if (!quiet) apiActivity(-1); }
}
async function runJob(path, body, label, onPoll) {
  if (S.busy) throw new Error("Another task is still running");
  setBusy(true, label);
  try {
    await api(path, body);
    let since = 0;
    for (;;) {
      await sleep(200);
      const st = await api("/api/job?since=" + since);
      since = st.n;
      st.lines.forEach(logLine);
      setProgress(st.progress, st.phase);
      if (onPoll) onPoll(st);
      if (st.state !== "running") {
        if (st.state === "error") throw new Error(st.error || "failed");
        return st.result;
      }
    }
  } finally { setBusy(false); }
}
let busyTimer = null;
const PROG = { p: null, t0: 0 };
const fmtDur = s => s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
function setBusy(on, label) {
  S.busy = on;
  $("#stDot").className = "dotst" + (on ? " busy" : "");
  $("#stMsg").textContent = on ? (label || "Working…") : "Ready";
  $("#prog").classList.toggle("on", on);
  $("#busy").classList.toggle("on", on);
  $("#runBtn").disabled = on || !S.model;
  clearInterval(busyTimer);
  if (on) {
    const slow = /Loading .*\.(3mf|gcode|gco|g|stl|obj)…/i.test(label || "");
    PROG.t0 = Date.now(); PROG.p = null;
    $("#busyLbl").textContent = label || "Working…";
    $("#busyPhase").textContent = "";
    setProgress(null);
    const tick = () => {
      const s = (Date.now() - PROG.t0) / 1000, p = PROG.p;
      let txt = s < 2 ? "" : `${fmtDur(s)} elapsed`;
      if (p != null && p > 0.03 && p < 1 && s > 3) txt += ` · about ${fmtDur(s / p * (1 - p))} left`;
      else if (slow && s > 8) txt += " · large prints are voxelised once, then cached, which can take a few minutes";
      $("#busyTime").textContent = txt;
    };
    tick(); busyTimer = setInterval(tick, 1000);
  } else { PROG.p = null; setProgress(0); $("#prog").classList.remove("indet"); }
}
// p: 0..1, or null/undefined while the length of the current step is unknown (moving bar)
function setProgress(p, phase) {
  const indet = p == null || (p === 0 && S.busy);
  PROG.p = indet ? null : p;
  for (const el of [$("#prog"), $("#busyBar")]) el.classList.toggle("indet", indet && S.busy);
  const w = indet ? "" : (100 * p).toFixed(1) + "%";
  $("#prog div").style.width = w; $("#busyBar div").style.width = w;
  $("#busyPct").textContent = indet ? "" : `${Math.floor(100 * p)} %`;
  $("#busyBar").setAttribute("aria-valuenow", indet ? "" : Math.floor(100 * p));
  if (phase) { $("#busyPhase").textContent = phase; $("#busyPhase").title = phase; }
}
function logLine(line) {
  const c = $("#console");
  const d = document.createElement("div");
  if (/^ERROR|Traceback|Error:/.test(line)) d.className = "err";
  else if (/Governing limit|max usable/.test(line)) d.className = "gov";
  else if (/^\s*\[|finished in/.test(line)) d.className = "dim";
  d.textContent = line;
  c.appendChild(d);
  while (c.childNodes.length > 3000) c.removeChild(c.firstChild);
  c.scrollTop = c.scrollHeight;
}
let toastTimer;
function toast(msg, info = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast on" + (info ? " info" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.className = "toast", info ? 3500 : 7000);
  if (!info) { $("#stDot").className = "dotst err"; $("#stMsg").textContent = msg.slice(0, 120); }
}

// ====================================================================== 3-D viewport
const V = {};
function initViewport() {
  const el = $("#viewport");
  try {
    V.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  } catch (e) {
    // No WebGL (old graphics driver, remote desktop, VM without a GPU): everything except the 3-D
    // view still works, so keep going with a renderer that draws nothing.
    console.warn("3-D view unavailable:", e);
    V.noGL = true;
    V.renderer = { domElement: document.createElement("canvas"), setPixelRatio() {}, setSize() {}, render() {} };
    const note = document.createElement("div");
    note.className = "no-gl";
    note.textContent = "3-D view unavailable: this computer's graphics (WebGL) could not be started. " +
      "Simulation, plots and reports still work.";
    el.appendChild(note);
  }
  V.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  el.prepend(V.renderer.domElement);
  V.scene = new THREE.Scene();
  V.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 20000);
  V.camera.position.set(120, 90, 160);
  V.controls = new THREE.OrbitControls(V.camera, V.renderer.domElement);
  V.controls.enableDamping = true; V.controls.dampingFactor = 0.12;
  V.controls.screenSpacePanning = true;
  V.scene.add(new THREE.HemisphereLight(0xdfe6ee, 0x3a3530, 0.75));
  const d1 = new THREE.DirectionalLight(0xffffff, 0.75); d1.position.set(1, 2, 1.6); V.scene.add(d1);
  const d2 = new THREE.DirectionalLight(0xffffff, 0.3); d2.position.set(-1.5, 0.5, -1); V.scene.add(d2);
  V.root = new THREE.Group(); V.scene.add(V.root);
  V.axes = new THREE.AxesHelper(12); V.scene.add(V.axes);
  V.boxGeo = new THREE.BoxGeometry(1, 1, 1);
  V.solidMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.62, metalness: 0.04 });
  V.cavMat = new THREE.MeshStandardMaterial({ color: 0x4aa3ff, roughness: 0.4, transparent: true, opacity: 0.38, depthWrite: false });
  V.raycaster = new THREE.Raycaster();
  new ResizeObserver(resizeViewport).observe(el);
  resizeViewport();
  makeGrid(200, 0);
  let down = null;
  const cv = V.renderer.domElement;
  cv.addEventListener("pointerdown", e => down = [e.clientX, e.clientY]);
  cv.addEventListener("pointerup", e => {
    if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 4) pickAt(e, true);
    down = null;
  });
  cv.addEventListener("pointermove", e => { V.hoverEvt = e; });
  cv.addEventListener("pointerleave", () => { V.hoverEvt = null; $("#hoverTip").style.display = "none"; });
  let last = performance.now();
  const loop = now => {
    const dt = Math.min(0.25, (now - last) / 1000); last = now;
    if (S.playing && S.frames.length > 1) {
      S.step += dt * S.speed;
      const end = S.frames.length - 1;
      if (S.step >= end) { S.step = end; setPlaying(false); }
      onStepChanged();
    }
    if (V.hoverEvt) { pickAt(V.hoverEvt, false); V.hoverEvt = null; }
    V.controls.update();
    V.renderer.render(V.scene, V.camera);
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
}
function resizeViewport() {
  const el = $("#viewport"), w = el.clientWidth, h = el.clientHeight;
  if (!w || !h) return;
  V.renderer.setSize(w, h);
  V.camera.aspect = w / h; V.camera.updateProjectionMatrix();
}
function makeGrid(size, y) {
  if (V.grid) V.scene.remove(V.grid);
  const div = Math.max(4, Math.round(size / 10));
  V.grid = new THREE.GridHelper(div * 10, div, 0x777777, 0x4c4c4c);
  V.grid.position.y = y;
  V.grid.material.transparent = true; V.grid.material.opacity = 0.85;
  V.grid.visible = S.toggles.grid;
  V.scene.add(V.grid);
  if (V.axes) V.axes.position.y = y + 0.02;
}
function disposeGroup(g) {
  while (g.children.length) {
    const c = g.children.pop();
    if (c.geometry && c.geometry !== V.boxGeo) c.geometry.dispose();
    if (c.material && c.material !== V.solidMat && c.material !== V.cavMat) c.material.dispose();
  }
}

function buildScene(info) {
  disposeGroup(V.root);
  const segs = info.segments, els = info.elements, secs = info.sections;
  const solid = [], cav = [];
  let ymin = 1e9, ymax = -1e9, zmin = 1e9, zmax = -1e9;
  segs.forEach((sg, k) => {
    const bx = secs[els[sg[2]].sec];
    for (const b of bx) {
      (b[5] ? cav : solid).push([k, b[0], b[1], b[2], b[3], b[4]]);
      if (!b[5]) { ymin = Math.min(ymin, b[0]); ymax = Math.max(ymax, b[1]); zmin = Math.min(zmin, b[2]); zmax = Math.max(zmax, b[3]); }
    }
  });
  if (!solid.length) { ymin = -1; ymax = 1; zmin = -1; zmax = 1; }
  V.bounds = { ymin, ymax, zmin, zmax };
  const pack = list => {
    const a = new Float32Array(list.length * 6);
    list.forEach((r, i) => a.set(r, i * 6));
    return a;
  };
  V.solidData = pack(solid); V.cavData = pack(cav);
  V.nSeg = segs.length;
  V.segLen = new Float32Array(segs.map(s => s[1] - s[0]));
  V.segMid = new Float32Array(segs.map(s => 0.5 * (s[0] + s[1])));
  V.segElem = segs.map(s => s[2]);
  V.segColor = new Float32Array(segs.length * 3);
  V.solid = new THREE.InstancedMesh(V.boxGeo, V.solidMat, Math.max(1, solid.length));
  V.solid.count = solid.length; V.solid.frustumCulled = false;
  V.solid.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  V.solid.setColorAt(0, new THREE.Color(1, 1, 1));
  V.root.add(V.solid);
  V.cav = new THREE.InstancedMesh(V.boxGeo, V.cavMat, Math.max(1, cav.length));
  V.cav.count = cav.length; V.cav.frustumCulled = false; V.cav.renderOrder = 2;
  V.root.add(V.cav);

  // tendon (first tendon offset per segment)
  V.tendonY = null; V.tendon = null; V.knot = null;
  if (info.type === "tdcr") {
    let lastY = null;
    const ty = new Float32Array(segs.length);
    segs.forEach((sg, k) => {
      const t = els[sg[2]].tendon_y;
      if (t && t.length) lastY = t[0];
      ty[k] = lastY ?? 0;
    });
    const first = segs.findIndex((sg) => (els[sg[2]].tendon_y || []).length);
    if (first > 0) for (let k = 0; k < first; k++) ty[k] = ty[first];
    V.tendonY = ty;
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array((segs.length + 2) * 3), 3));
    V.tendon = new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0xffc857 }));
    V.tendon.frustumCulled = false;
    V.knot = new THREE.Mesh(new THREE.SphereGeometry(0.9, 16, 12), new THREE.MeshStandardMaterial({ color: 0xffc857, roughness: 0.5 }));
    V.root.add(V.tendon, V.knot);
  }
  V.tendons3d = null;
  if (info.is3d) {
    const cols = [0xffc857, 0x4cc9f0, 0xf72585, 0x90be6d];
    V.tendons3d = info.tendons3d.map(T => {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(segs.length * 3), 3));
      const ln = new THREE.Line(g, new THREE.LineBasicMaterial({ color: cols[T.seg % cols.length] }));
      ln.frustumCulled = false; V.root.add(ln); return ln;
    });
  }
  // clamp, ghost envelope, section plane
  const th0 = info.base_angle * Math.PI / 180, c0 = Math.cos(th0), s0 = Math.sin(th0);
  const cl = info.clamp_length > 0 ? info.clamp_length : 6;
  V.clampLen = cl;
  const yc = 0.5 * (ymin + ymax), zc = 0.5 * (zmin + zmax), H = ymax - ymin, W = zmax - zmin, L = info.length;
  const clamp = new THREE.Mesh(new THREE.BoxGeometry(cl, H + 5, W + 5), new THREE.MeshStandardMaterial({ color: 0x5c5f63, roughness: 0.45, metalness: 0.35 }));
  clamp.position.set(-c0 * cl / 2 + (-s0) * yc, -s0 * cl / 2 + c0 * yc, zc);
  clamp.rotation.z = th0;
  V.root.add(clamp);
  const gh = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(L, H, W)),
    new THREE.LineDashedMaterial({ color: 0xcfcfcf, dashSize: 1.6, gapSize: 1.2, transparent: true, opacity: 0.55 }));
  gh.computeLineDistances();
  gh.position.set(c0 * L / 2 + (-s0) * yc, s0 * L / 2 + c0 * yc, zc);
  gh.rotation.z = th0;
  V.ghost = gh; V.root.add(gh);
  const pm = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ color: 0xf58113, transparent: true, opacity: 0.32, side: THREE.DoubleSide, depthWrite: false }));
  const pe = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-.5, -.5, 0), new THREE.Vector3(.5, -.5, 0), new THREE.Vector3(.5, .5, 0), new THREE.Vector3(-.5, .5, 0)]),
    new THREE.LineBasicMaterial({ color: 0xffa24a }));
  V.plane = new THREE.Group(); V.plane.add(pm, pe); V.plane.matrixAutoUpdate = false; V.plane.visible = false;
  pm.renderOrder = 3; V.root.add(V.plane);
  // grid below everything
  const lowest = Math.min(-s0 * cl, 0) + Math.min(0, c0 * ymin) - 0.5;
  makeGrid(Math.max(60, Math.ceil(L * 3 / 10) * 10), Math.min(lowest, -s0 * cl - 0.01));
  applyToggles();
  V.straight = straightFrame(info);
  updateMeshes(V.straight);
  fitCamera("reset", true);
  $("#vpEmpty").style.display = "none";
}

function straightFrame(info) {
  const th0 = info.base_angle * Math.PI / 180, n = V.nSeg;
  const f = { x: new Float32Array(n), y: new Float32Array(n), th: new Float32Array(n).fill(th0),
              e0: new Float32Array(n), k: new Float32Array(n), u: new Float32Array(n), m: new Int16Array(n).fill(-1), tf: new Float32Array(n) };
  for (let i = 0; i < n; i++) { f.x[i] = V.segMid[i] * Math.cos(th0); f.y[i] = V.segMid[i] * Math.sin(th0); }
  if (info.is3d) {
    // full pose: r (3n) and frame R (9n, columns d1 d2 d3) - straight along the base frame
    const R0 = info.R0;
    f.r = new Float32Array(3 * n); f.R = new Float32Array(9 * n); f.k1 = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      for (let c = 0; c < 3; c++) f.r[3 * i + c] = V.segMid[i] * R0[6 + c];
      f.R.set(R0, 9 * i);
    }
  }
  return f;
}
function prepFrames(sw) {
  return sw.frames.map(fr => ({
    x: Float32Array.from(fr.x), y: Float32Array.from(fr.y), th: Float32Array.from(fr.th),
    e0: Float32Array.from(fr.e0), k: Float32Array.from(fr.k), u: Float32Array.from(fr.u.map(v => v ?? 0)),
    m: Int16Array.from(fr.m), tf: Float32Array.from(fr.tf), raw: fr,
    ...(fr.r ? { r: Float32Array.from(fr.r), R: Float32Array.from(fr.R), k1: Float32Array.from(fr.k1) } : {}),
  }));
}
function lerpFrame(t) {
  const F = S.frames;
  if (!F.length) return V.straight;
  const i0 = Math.max(0, Math.min(F.length - 1, Math.floor(t))), i1 = Math.min(F.length - 1, i0 + 1), a = t - i0;
  if (a < 1e-4 || i0 === i1) return F[i0];
  const A = F[i0], B = F[i1], n = A.x.length;
  const o = V._lf && V._lf.x.length === n && !!V._lf.r === !!A.r ? V._lf : (V._lf = { x: new Float32Array(n), y: new Float32Array(n), th: new Float32Array(n), e0: new Float32Array(n), k: new Float32Array(n), u: new Float32Array(n), m: null, tf: new Float32Array(n),
    ...(A.r ? { r: new Float32Array(3 * n), R: new Float32Array(9 * n), k1: new Float32Array(n) } : {}) });
  for (const key of (A.r ? ["x", "y", "th", "e0", "k", "u", "tf", "r", "R", "k1"] : ["x", "y", "th", "e0", "k", "u", "tf"])) {
    const p = A[key], q = B[key], r = o[key];
    for (let i = 0; i < p.length; i++) r[i] = p[i] + (q[i] - p[i]) * a;
  }
  o.m = (a < 0.5 ? A : B).m;
  return o;
}

function segColor(f, k, mats) {
  const u = f.u[k];
  switch (S.colorMode) {
    case "util": return ramp(UTIL_RGB, u);
    case "mode": {
      const mi = f.m ? f.m[k] : -1;
      if (mi < 0 || u < 0.02 || !S.sweep) return [0.42, 0.42, 0.42];
      const c = hex2rgb(modeColor(S.sweep.modes[mi])), t = Math.max(0.25, Math.min(1, u / 0.8));
      return [0.42 + (c[0] - 0.42) * t, 0.42 + (c[1] - 0.42) * t, 0.42 + (c[2] - 0.42) * t];
    }
    default: return null;
  }
}

// instance matrix of a box at segment k spanning y0..y1, z0..z1 of the section, axial length lx
function placeBox(M, o, f, k, y0, y1, z0, z1, lx, shrink) {
  const ly = (y1 - y0) * shrink, lz = (z1 - z0) * shrink, yc = 0.5 * (y0 + y1), zc = 0.5 * (z0 + z1);
  if (f.R) {
    const R = f.R, b = 9 * k, r = f.r;
    // columns: d3 * lx, d1 * ly, d2 * lz ; translation r + d1 yc + d2 zc
    M[o] = R[b + 6] * lx; M[o + 1] = R[b + 7] * lx; M[o + 2] = R[b + 8] * lx; M[o + 3] = 0;
    M[o + 4] = R[b] * ly; M[o + 5] = R[b + 1] * ly; M[o + 6] = R[b + 2] * ly; M[o + 7] = 0;
    M[o + 8] = R[b + 3] * lz; M[o + 9] = R[b + 4] * lz; M[o + 10] = R[b + 5] * lz; M[o + 11] = 0;
    M[o + 12] = r[3 * k] + R[b] * yc + R[b + 3] * zc;
    M[o + 13] = r[3 * k + 1] + R[b + 1] * yc + R[b + 4] * zc;
    M[o + 14] = r[3 * k + 2] + R[b + 2] * yc + R[b + 5] * zc; M[o + 15] = 1;
    return;
  }
  const th = f.th[k], c = Math.cos(th), s = Math.sin(th);
  M[o] = c * lx; M[o + 1] = s * lx; M[o + 2] = 0; M[o + 3] = 0;
  M[o + 4] = -s * ly; M[o + 5] = c * ly; M[o + 6] = 0; M[o + 7] = 0;
  M[o + 8] = 0; M[o + 9] = 0; M[o + 10] = lz; M[o + 11] = 0;
  M[o + 12] = f.x[k] - s * yc; M[o + 13] = f.y[k] + c * yc; M[o + 14] = zc; M[o + 15] = 1;
}
// point at section offset (y, z) of segment k, axial offset h from the segment centre
function sectionPoint(f, k, y, z, h = 0) {
  if (f.R) {
    const R = f.R, b = 9 * k, r = f.r;
    return [r[3 * k] + R[b] * y + R[b + 3] * z + R[b + 6] * h, r[3 * k + 1] + R[b + 1] * y + R[b + 4] * z + R[b + 7] * h,
            r[3 * k + 2] + R[b + 2] * y + R[b + 5] * z + R[b + 8] * h];
  }
  const c = Math.cos(f.th[k]), s = Math.sin(f.th[k]);
  return [f.x[k] - s * y + c * h, f.y[k] + c * y + s * h, z];
}
function fibreStrain(f, k, y, z) { return f.e0[k] - f.k[k] * y + (f.k1 ? f.k1[k] * z : 0); }

function updateMeshes(f) {
  if (!V.solid) return;
  const info = S.model, D = V.solidData, n = D.length / 6;
  const M = V.solid.instanceMatrix.array, C = V.solid.instanceColor ? V.solid.instanceColor.array : null;
  const sel = S.selRegion ? new Set(S.selRegion) : null;
  const emax = S.strainMax || 0.05;
  for (let k = 0; k < V.nSeg; k++) {
    const c = segColor(f, k);
    if (c) V.segColor.set(c, k * 3);
  }
  for (let i = 0; i < n; i++) {
    const k = D[i * 6], y0 = D[i * 6 + 1], y1 = D[i * 6 + 2], z0 = D[i * 6 + 3], z1 = D[i * 6 + 4], mat = D[i * 6 + 5];
    const e = fibreStrain(f, k, 0.5 * (y0 + y1), 0.5 * (z0 + z1));
    const lx = V.segLen[k] * Math.max(0.05, 1 + e) * 1.015;
    placeBox(M, i * 16, f, k, y0, y1, z0, z1, lx, 1.0);
    if (C) {
      let col;
      if (S.colorMode === "strain") col = ramp(DIV_RGB, e / emax);
      else if (S.colorMode === "material") col = hex2rgb(MAT_COLORS[mat % MAT_COLORS.length]);
      else col = V.segColor.subarray(k * 3, k * 3 + 3);
      let r = col[0], g = col[1], b = col[2];
      if (sel && sel.has(k)) { r = r * 0.45 + 0.96 * 0.55; g = g * 0.45 + 0.5 * 0.55; b = b * 0.45 + 0.07 * 0.55; }
      C[i * 3] = r; C[i * 3 + 1] = g; C[i * 3 + 2] = b;
    }
  }
  V.solid.instanceMatrix.needsUpdate = true;
  if (V.solid.instanceColor) V.solid.instanceColor.needsUpdate = true;
  // cavities
  const Dc = V.cavData, nc = Dc.length / 6, Mc = V.cav.instanceMatrix.array;
  for (let i = 0; i < nc; i++) {
    const k = Dc[i * 6], y0 = Dc[i * 6 + 1], y1 = Dc[i * 6 + 2], z0 = Dc[i * 6 + 3], z1 = Dc[i * 6 + 4];
    const e = fibreStrain(f, k, 0.5 * (y0 + y1), 0.5 * (z0 + z1)), lx = V.segLen[k] * Math.max(0.05, 1 + e) * 1.01;
    placeBox(Mc, i * 16, f, k, y0, y1, z0, z1, lx, 0.98);
  }
  V.cav.instanceMatrix.needsUpdate = true;
  // 3-D tendons: one polyline per tendon, coloured by segment
  if (V.tendons3d) {
    const tl = S.model.tendons3d;
    V.tendons3d.forEach((ln, t) => {
      const P = ln.geometry.attributes.position.array, T = tl[t];
      let n = 0;
      for (let k = 0; k < V.nSeg && V.segMid[k] <= T.s_end + 1e-6; k++) {
        const q = sectionPoint(f, k, T.y, T.z); P[3 * n] = q[0]; P[3 * n + 1] = q[1]; P[3 * n + 2] = q[2]; n++;
      }
      ln.geometry.setDrawRange(0, n); ln.geometry.attributes.position.needsUpdate = true;
    });
  }
  // tendon
  if (V.tendon) {
    const P = V.tendon.geometry.attributes.position.array, ty = V.tendonY;
    const th0 = info.base_angle * Math.PI / 180, c0 = Math.cos(th0), s0 = Math.sin(th0);
    P[0] = -c0 * V.clampLen - s0 * ty[0]; P[1] = -s0 * V.clampLen + c0 * ty[0]; P[2] = 0;
    P[3] = -s0 * ty[0]; P[4] = c0 * ty[0]; P[5] = 0;
    for (let k = 0; k < V.nSeg; k++) {
      const c = Math.cos(f.th[k]), s = Math.sin(f.th[k]);
      P[(k + 2) * 3] = f.x[k] - s * ty[k]; P[(k + 2) * 3 + 1] = f.y[k] + c * ty[k]; P[(k + 2) * 3 + 2] = 0;
    }
    V.tendon.geometry.attributes.position.needsUpdate = true;
    const kl = V.nSeg - 1, c = Math.cos(f.th[kl]), s = Math.sin(f.th[kl]), h = V.segLen[kl] / 2;
    V.knot.position.set(f.x[kl] + c * h - s * ty[kl], f.y[kl] + s * h + c * ty[kl], 0);
  }
  updatePlane(f);
}

function updatePlane(f) {
  if (!V.plane) return;
  if (S.sel === null || S.sel === undefined) { V.plane.visible = false; return; }
  const k = S.sel, th = f.th[k], c = Math.cos(th), s = Math.sin(th);
  const b = V.bounds, W = b.ymax - b.ymin + 3, H = b.zmax - b.zmin + 3, yc = 0.5 * (b.ymin + b.ymax);
  const m = V.plane.matrix.elements;
  if (f.R) {
    const R = f.R, o = 9 * k, zc = 0.5 * (b.zmin + b.zmax), q = sectionPoint(f, k, yc, zc);
    m[0] = R[o] * W; m[1] = R[o + 1] * W; m[2] = R[o + 2] * W; m[3] = 0;
    m[4] = R[o + 3] * H; m[5] = R[o + 4] * H; m[6] = R[o + 5] * H; m[7] = 0;
    m[8] = R[o + 6]; m[9] = R[o + 7]; m[10] = R[o + 8]; m[11] = 0;
    m[12] = q[0]; m[13] = q[1]; m[14] = q[2]; m[15] = 1;
    V.plane.matrixWorldNeedsUpdate = true; V.plane.visible = true;
    return;
  }
  m[0] = -s * W; m[1] = c * W; m[2] = 0; m[3] = 0;
  m[4] = 0; m[5] = 0; m[6] = H; m[7] = 0;
  m[8] = c; m[9] = s; m[10] = 0; m[11] = 0;
  m[12] = f.x[k] - s * yc; m[13] = f.y[k] + c * yc; m[14] = 0.5 * (b.zmin + b.zmax); m[15] = 1;
  V.plane.matrixWorldNeedsUpdate = true;
  V.plane.visible = true;
}

function currentFrame() { return S.frames.length ? lerpFrame(S.step) : V.straight; }

function sceneBox() {
  if (S.model && S.model.is3d) {
    let lo = [1e9, 1e9, 1e9], hi = [-1e9, -1e9, -1e9];
    const add = f => { for (let i = 0; i < f.r.length; i += 3) for (let c = 0; c < 3; c++) { lo[c] = Math.min(lo[c], f.r[i + c]); hi[c] = Math.max(hi[c], f.r[i + c]); } };
    if (S.frames.length) S.frames.forEach(add); else if (V.straight) add(V.straight);
    const pad = V.bounds ? Math.max(V.bounds.ymax - V.bounds.ymin, 4) : 5;
    return { cx: (lo[0] + hi[0]) / 2, cy: (lo[1] + hi[1]) / 2, cz: (lo[2] + hi[2]) / 2,
             r: Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) / 2 + pad };
  }
  const pts = [];
  const add = f => { for (let k = 0; k < f.x.length; k += Math.max(1, (f.x.length / 40) | 0)) pts.push([f.x[k], f.y[k]]); pts.push([f.x[f.x.length - 1], f.y[f.y.length - 1]]); };
  if (S.frames.length) { add(S.frames[0]); add(S.frames[S.frames.length - 1]); } else if (V.straight) add(V.straight);
  let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
  for (const [x, y] of pts) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const pad = V.bounds ? Math.max(V.bounds.ymax - V.bounds.ymin, 4) : 5;
  return { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, r: Math.max(x1 - x0, y1 - y0) / 2 + pad };
}
function fitCamera(view, instant) {
  if (!S.model) return;
  const b = sceneBox(), d = b.r / Math.tan(V.camera.fov * Math.PI / 360) * 1.25;
  const cz = b.cz || 0, tgt = new THREE.Vector3(b.cx, b.cy, cz);
  let pos;
  if (view === "front") pos = new THREE.Vector3(b.cx, b.cy, cz + d);
  else if (view === "side") pos = new THREE.Vector3(b.cx + d, b.cy, cz + 0.001);
  else if (view === "top") pos = new THREE.Vector3(b.cx, b.cy + d, cz + 0.001);
  else pos = new THREE.Vector3(b.cx + d * 0.55, b.cy + d * 0.35, cz + d * 0.8);
  V.controls.target.copy(tgt);
  V.camera.position.copy(pos);
  V.camera.near = Math.max(0.05, d / 500); V.camera.far = d * 50; V.camera.updateProjectionMatrix();
  V.controls.update();
}

function pickAt(e, click) {
  if (!V.solid || !V.solid.count) return;
  const r = V.renderer.domElement.getBoundingClientRect();
  const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  V.raycaster.setFromCamera(p, V.camera);
  const hit = V.raycaster.intersectObject(V.solid, false)[0];
  const tip = $("#hoverTip");
  if (!hit || hit.instanceId === undefined) {
    tip.style.display = "none";
    if (click) select(null);
    return;
  }
  const k = V.solidData[hit.instanceId * 6];
  if (click) { select(k, null); return; }
  const f = currentFrame(), el = S.model.elements[V.segElem[k]];
  const mi = f.m ? f.m[k] : -1;
  const mode = S.sweep && mi >= 0 ? S.sweep.mode_labels[S.sweep.modes[mi]] : "";
  tip.innerHTML = `s = <b>${fmt(V.segMid[k], 1)}</b> mm · ${esc(el.kind.replace(/\s*@.*/, ""))}` +
    (S.sweep ? `<br>utilisation <b>${fmt(f.u[k], 2)}</b>${mode ? " · " + esc(mode) : ""}` : "");
  tip.style.display = "block";
  tip.style.left = (e.clientX - r.left + 14) + "px";
  tip.style.top = (e.clientY - r.top + 12) + "px";
}

function applyToggles() {
  const t = S.toggles;
  if (V.grid) V.grid.visible = t.grid;
  if (V.axes) V.axes.visible = t.axes;
  if (V.ghost) V.ghost.visible = t.ghost;
  if (V.tendon) { V.tendon.visible = t.tendon; V.knot.visible = t.tendon; }
  if (V.tendons3d) V.tendons3d.forEach(l => l.visible = t.tendon);
  if (V.cav) V.cav.visible = t.tendon;
  V.solidMat.transparent = t.xray; V.solidMat.opacity = t.xray ? 0.3 : 1; V.solidMat.depthWrite = !t.xray;
  V.solidMat.needsUpdate = true;
  $$("[data-toggle]").forEach(b => b.classList.toggle("on", !!t[b.dataset.toggle]));
}

// ====================================================================== legend + stats
function updateLegend() {
  const L = $("#legend");
  if (!S.model) { L.style.display = "none"; return; }
  L.style.display = "block";
  if (S.colorMode === "util") {
    L.innerHTML = `<div class="lt">Utilisation = demand / capacity</div><div class="bar" style="background:${gradCss(UTIL_STOPS, 0, 1.5)}"></div>
      <div class="ticks"><span>0</span><span>0.5</span><span>1.0</span><span>1.5</span></div>` +
      (S.sweep ? "" : `<div class="lt" style="margin:6px 0 0">Run the simulation to see stresses.</div>`);
  } else if (S.colorMode === "strain") {
    const m = (S.strainMax || 0.05) * 100;
    L.innerHTML = `<div class="lt">Axial strain (fibre), %</div><div class="bar" style="background:${gradCss(DIV_STOPS, -1, 1)}"></div>
      <div class="ticks"><span>−${fmt(m, 0)}</span><span>0</span><span>+${fmt(m, 0)}</span></div>`;
  } else if (S.colorMode === "material") {
    L.innerHTML = `<div class="lt">Material</div>` + S.model.materials.map((m, i) =>
      `<div class="sw"><i style="background:${MAT_COLORS[i % MAT_COLORS.length]}"></i>${esc(m.name)}</div>`).join("") +
      (V.cavData && V.cavData.length ? `<div class="sw"><i style="background:#4aa3ff;opacity:.6"></i>pressurised chamber</div>` : "");
  } else {
    const used = new Set();
    S.frames.forEach(f => f.m.forEach((mi, k) => { if (mi >= 0 && f.u[k] > 0.02) used.add(mi); }));
    L.innerHTML = `<div class="lt">Governing failure mode (intensity = utilisation)</div>` +
      ([...used].map(mi => S.sweep.modes[mi]).map(m => `<div class="sw"><i style="background:${modeColor(m)}"></i>${esc(S.sweep.mode_labels[m])}</div>`).join("") || `<div class="muted">–</div>`);
  }
}
function fmtCycles(N) {
  if (N === null || N === undefined) return "–";
  if (N >= 0.99e12) return "no fatigue failure";
  if (N < 1) return "fails on 1st cycle";
  for (const [v, sfx] of [[1e9, "billion"], [1e6, "million"], [1e3, "thousand"]]) if (N >= v) return `${(N / v).toPrecision(3)} ${sfx}`;
  return `${Math.round(N)} cycles`;
}
function nearestStep() { return Math.max(0, Math.min(S.frames.length - 1, Math.round(S.step))); }
function updateStats() {
  if (!S.sweep) {
    ["#stLoad", "#stAngle", "#stTip", "#stUtil", "#stStep", "#stLife"].forEach(s => $(s).textContent = "–");
    return;
  }
  const t = S.step, F = S.sweep, i0 = Math.floor(t), i1 = Math.min(F.loads.length - 1, i0 + 1), a = t - i0;
  const load = F.loads[i0] + (F.loads[i1] - F.loads[i0]) * a, ang = F.angles[i0] + (F.angles[i1] - F.angles[i0]) * a;
  const i = nearestStep(), fr = S.frames[i].raw;
  $("#stLoad").textContent = `${fmt(load, F.unit === "kPa" ? 1 : 2)} ${F.unit}`;
  $("#stAngle").textContent = `${fmt(ang, 1)}°`;
  $("#stTip").textContent = fr.r ? `${fmt(fr.tip[0], 1)}, ${fmt(fr.tip[1], 1)}, ${fmt(fr.tip[2], 1)} mm`
                                 : `${fmt(fr.tip[0], 1)}, ${fmt(fr.tip[1], 1)} mm`;
  const cyc = (F.extra || {}).cycles;
  $("#stLife").textContent = cyc ? fmtCycles(cyc[i]) : "–";
  $("#stLife").title = cyc && F.extra.cycles_where ? F.extra.cycles_where[i] : "";
  const g = fr.gov;
  $("#stUtil").innerHTML = g && g[0] ? `<span style="color:${rgbCss(ramp(UTIL_RGB, g[1]))}">${fmt(g[1], 2)}</span>` : "0";
  $("#stUtil").title = g && g[0] ? F.mode_labels[g[0]] || g[0] : "";
  $("#stStep").textContent = `${i} / ${F.loads.length - 1}`;
}

// ====================================================================== step handling
let secTimer = null, alongTimer = null;
function onStepChanged() {
  const f = currentFrame();
  updateMeshes(f);
  updateStats();
  $("#timeline").value = S.step;
  const i = nearestStep();
  if (i !== S.lastInt) {
    S.lastInt = i;
    updateStepMarkers();
    updateTreeDots();
    clearTimeout(alongTimer); alongTimer = setTimeout(fetchAlong, S.playing ? 250 : 60);
    if (S.sel !== null) { clearTimeout(secTimer); secTimer = setTimeout(fetchSection, S.playing ? 350 : 80); }
    else renderInspector();
  }
}
function setStep(v) { S.step = Math.max(0, Math.min(Math.max(0, S.frames.length - 1), v)); onStepChanged(); }
function setPlaying(on) {
  if (on && !S.frames.length) return;
  if (on && S.step >= S.frames.length - 1) S.step = 0;
  S.playing = on;
  $("#playIco").innerHTML = on ? '<path d="M6 5h4v14H6zm8 0h4v14h-4z"/>' : '<path d="M8 5v14l11-7z"/>';
  if (!on) { clearTimeout(secTimer); if (S.sel !== null) fetchSection(); }
}

// ====================================================================== selection + inspector
function select(k, region) {
  S.sel = (k === null || k === undefined) ? null : k;
  S.selRegion = region || null;
  if (S.sel === null && !region) { S.section = null; }
  updateMeshes(currentFrame());
  renderTree();
  if (S.sel !== null) fetchSection(); else renderInspector();
  if (S.along) drawAlong();
}
async function fetchSection() {
  if (S.sel === null) return;
  if (!S.sweep) { S.section = null; renderInspector(); return; }
  try {
    const s = V.segMid[S.sel];
    S.section = await api(`/api/section?step=${nearestStep()}&s=${s}`);
    renderInspector();
  } catch (e) { toast(e.message); }
}
function comp(id, title, body, badge = "", openDefault = true) {
  const open = S.compOpen[id] ?? openDefault;
  return `<div class="comp${open ? "" : " closed"}" data-comp="${id}"><div class="comp-h"><span class="caret">${open ? "▼" : "▶"}</span>${title}<span class="badge">${badge}</span></div><div class="comp-b">${body}</div></div>`;
}
const kv = rows => `<div class="kv">${rows.map(([k, v, cls]) => `<span>${esc(k)}</span><span class="val ${cls || ""}" title="${esc(String(v))}">${esc(String(v))}</span>`).join("")}</div>`;

function renderInspector() {
  const el = $("#inspector"), m = S.model;
  if (!m) { el.innerHTML = `<div class="empty-note">Select a part of the robot in the 3-D view or the Entity Tree.</div>`; return; }
  let h = "";
  // selection
  if (S.sel !== null) {
    const k = S.sel, e = m.elements[V.segElem[k]], f = currentFrame(), sec = S.section;
    const th = f.th[k] * 180 / Math.PI;
    let b = kv([["Feature", e.kind.replace(/\s*@.*/, ""), "txt"], ["Arc length s", `${fmt(V.segMid[k], 2)} mm`], ["Stress conc. Kt", fmt(e.Kt, 2)]]);
    if (f.r) {
      const q = sectionPoint(f, k, 0, 0), t = [f.R[9 * k + 6], f.R[9 * k + 7], f.R[9 * k + 8]];
      b += `<div class="kv" style="margin-top:3px"><span>Position</span><div class="xyz"><span class="val x">${fmt(q[0], 2)}</span><span class="val y">${fmt(q[1], 2)}</span><span class="val z">${fmt(q[2], 2)}</span></div>
            <span>Tangent</span><div class="xyz"><span class="val x">${fmt(t[0], 3)}</span><span class="val y">${fmt(t[1], 3)}</span><span class="val z">${fmt(t[2], 3)}</span></div></div>`;
    } else
    b += `<div class="kv" style="margin-top:3px"><span>Position</span><div class="xyz"><span class="val x">${fmt(f.x[k], 2)}</span><span class="val y">${fmt(f.y[k], 2)}</span><span class="val z">0.00</span></div>
          <span>Orientation</span><div class="xyz"><span class="val x">0.0</span><span class="val y">0.0</span><span class="val z">${fmt(th, 1)}°</span></div></div>`;
    if (sec) {
      b += kv([["Axial strain ε₀", `${fmt(sec.eps0 * 100, 2)} %`], ["Curvature κ", `${fmt(sec.kappa, 4)} 1/mm`],
               ["Bend radius", Math.abs(sec.kappa) > 1e-6 ? `${fmt(1 / Math.abs(sec.kappa), 1)} mm` : "∞"],
               ["Axial force N", `${fmt(sec.N, 3)} N`], ["Moment M", `${fmt(sec.M, 2)} N·mm`],
               ...(sec.tendon_force !== null && m.type === "tdcr" ? [["Tendon tension", `${fmt(sec.tendon_force, 2)} N`]] : []),
               ["Bending stiff. EI₀", `${fmt(sec.EI0, 0)} N·mm²`],
               ...(sec.psi !== null && sec.psi !== undefined ? [["Local bending axis", `${sec.psi}° (section shown rotated)`, "txt"]] : []),
               ...(sec.cycles !== null && sec.cycles !== undefined ? [["Fatigue life here", fmtCycles(sec.cycles), "txt"]] : [])]);
    }
    h += comp("sel", "Selected section", b, `${fmt(V.segMid[k], 1)} mm`);
    if (sec) {
      const rows = Object.entries(sec.util).sort((a, b) => b[1][0] - a[1][0]);
      let ub = rows.map(([mode, [u, det, glob]]) => {
        const c = rgbCss(ramp(UTIL_RGB, u));
        return `<div class="ubar"><div class="ut"><span>${esc(S.sweep.mode_labels[mode] || mode)}</span>${glob ? "<small>whole robot</small>" : ""}</div><span class="num" style="color:${c}">${fmt(u, 2)}</span>
          <div class="track"><div class="fill" style="width:${Math.min(100, u / 1.5 * 100)}%;background:${c}"></div></div>${det ? `<div class="det" title="${esc(det)}">${esc(det)}</div>` : ""}</div>`;
      }).join("") || `<div class="muted">No failure mode loaded here.</div>`;
      h += comp("util", "Failure utilisation", ub, `@ ${fmt(sec.load, 1)} ${sec.unit}`);
      const modes = [["stress", "Stress"], ["strain", "Strain"], ["material", "Material"], ["fill", "Fill"]];
      h += comp("xsec", "Cross-section", `<div class="secview"><div class="seg">${modes.map(([v, l]) => `<button data-sec="${v}" class="${S.secMode === v ? "on" : ""}">${l}</button>`).join("")}</div><canvas id="secCanvas"></canvas></div>`);
    } else if (!S.sweep) {
      h += comp("util", "Failure utilisation", `<div class="muted">Run the simulation to evaluate this section.</div>`);
    }
  } else if (S.selRegion) {
    h += comp("sel", "Selected region", `<div class="muted">${S.selRegion.length} segments highlighted. Click a slice in the 3-D view to inspect it.</div>`);
  }
  // limits
  if (S.sweep) {
    const sw = S.sweep, gov = sw.governing;
    const lims = Object.entries(sw.limits).sort((a, b) => a[1].load - b[1].load);
    let lb = lims.map(([k, L]) => `<div class="limit${k === gov ? " gov" : ""}" data-limit="${k}" style="cursor:pointer"><i style="background:${modeColor(k)}"></i>
        <div>${esc(L.label)}${k === gov ? " ◀ governs" : ""}<div class="lw">${esc(L.where || "")}</div></div>
        <div class="lv">${fmt(L.load, sw.unit === "kPa" ? 0 : 1)} ${sw.unit}<br>${fmt(L.angle, 1)}°</div></div>`).join("");
    const ex = sw.extra || {};
    const kn = [["Max usable angle", gov ? `${fmt(sw.limits[gov].angle, 1)}°` : "–"],
                ["Load needed", gov ? `${fmt(sw.limits[gov].load, 2)} ${sw.unit}` : "–"],
                ["Tip stiffness (0)", ex.k0 !== undefined ? `${fmt(ex.k0, 3)} N/mm` : "–"],
                ["Tip stiffness (limit)", ex.k_lim !== undefined ? `${fmt(ex.k_lim, 3)} N/mm` : "–"]];
    if (ex.blocked_force !== undefined) kn.push(["Blocked tip force", `${fmt(ex.blocked_force, 2)} N`]);
    if (ex.cycles) {
      const half = gov ? sw.limits[gov].load * 0.5 : sw.loads[sw.loads.length - 1] * 0.5;
      let j = 0; while (j < sw.loads.length - 1 && sw.loads[j + 1] <= half) j++;
      kn.push([`Fatigue life at ${fmt(sw.loads[j], 1)} ${sw.unit}`, fmtCycles(ex.cycles[j]), "txt"]);
    }
    if (sw.is3d && sw.frames.length) {
      const fl = sw.frames[sw.frames.length - 1];
      kn.push(["Bend direction (end)", `${fmt(fl.bend_dir, 1)}°`], ["Twist at tip (end)", `${fmt(fl.twist, 2)}°`]);
    }
    h += comp("limits", "Limits & key numbers", kv(kn) + `<div style="margin-top:6px">${lb}</div>`, gov ? esc(sw.limits[gov].label.split(" (")[0]) : "");
  }
  // model
  const mb = [["Name", m.name, "txt"], ["Robot type", m.type_info ? m.type_info.label : m.type, "txt"],
              ...(m.process ? [["Made by", m.process.label + (m.process.source !== "built-in" ? ` (pack: ${m.process.source})` : ""), "txt"]] : []),
              ["Source", m.kind === "parametric_tdcr" ? "parametric design" : m.kind === "tdcr3d" ? "3-D multi-segment design" : (m.source_kind || "part"), "txt"],
              ["Length", `${fmt(m.length, 1)} mm`], ["Print orientation", m.ctx.orientation, "txt"],
              ["Layer height", `${fmt(m.ctx.layer_height, 2)} mm`]];
  Object.entries(m.tool_mat || {}).forEach(([k, v]) => mb.push([/^\d+$/.test(k) ? `Extruder ${k}` : k, v, "txt"]));
  if (m.print) {
    const p = m.print, add = (k, l, u = "") => { if (p[k] !== undefined && p[k] !== null && p[k] !== "") mb.push([l, `${p[k]}${u}`]); };
    add("layer_height", "Slicer layer", " mm"); add("line_width", "Line width", " mm"); add("wall_loops", "Wall loops");
    add("infill_density_pct", "Infill", " %"); add("infill_pattern", "Infill pattern"); add("nozzle_temp", "Nozzle temp", " °C");
    add("filament_name", "Filament");
  }
  h += comp("model", "Model", kv(mb), m.type.toUpperCase());
  if ((m.warnings || []).length || (S.sweep && S.sweep.warnings.length)) {
    const w = [...new Set([...(m.warnings || []), ...(S.sweep ? S.sweep.warnings : [])])];
    h += comp("warn", "Warnings", w.map(x => `<div class="warn">⚠ ${esc(x)}</div>`).join(""), w.length);
  }
  h += comp("desc", "Model description", `<pre class="desc">${esc(m.describe)}${m.chambers ? "\n\n" + esc(m.chambers) : ""}</pre>`, "", false);
  el.innerHTML = h;
  $$(".comp-h", el).forEach(hd => hd.onclick = () => {
    const c = hd.parentElement, id = c.dataset.comp; c.classList.toggle("closed");
    S.compOpen[id] = !c.classList.contains("closed"); hd.querySelector(".caret").textContent = S.compOpen[id] ? "▼" : "▶";
    if (id === "xsec") drawSection();
  });
  $$("[data-sec]", el).forEach(b => b.onclick = () => { S.secMode = b.dataset.sec; $$("[data-sec]", el).forEach(x => x.classList.toggle("on", x === b)); drawSection(); });
  $$("[data-limit]", el).forEach(d => d.onclick = () => gotoLimit(d.dataset.limit));
  drawSection();
}

function drawSection() {
  const cv = $("#secCanvas"), sec = S.section;
  if (!cv || !sec) return;
  const r = cv.getBoundingClientRect(); if (!r.width) return;
  const dpr = window.devicePixelRatio || 1;
  cv.width = r.width * dpr; cv.height = r.height * dpr;
  const g = cv.getContext("2d"); g.scale(dpr, dpr);
  const W = r.width, H = r.height, n = sec.y.length;
  let z0 = 1e9, z1 = -1e9, y0 = 1e9, y1 = -1e9;
  for (let i = 0; i < n; i++) { z0 = Math.min(z0, sec.z[i]); z1 = Math.max(z1, sec.z[i]); y0 = Math.min(y0, sec.y[i]); y1 = Math.max(y1, sec.y[i]); }
  const pad = 26, sc = Math.min((W - 2 * pad - 40) / (z1 - z0 + sec.px), (H - 2 * pad) / (y1 - y0 + sec.px));
  const ox = pad + (W - 40 - 2 * pad - sc * (z1 - z0)) / 2, oy = H - pad - (H - 2 * pad - sc * (y1 - y0)) / 2;
  const X = z => ox + (z - z0) * sc, Y = y => oy - (y - y0) * sc, ps = Math.max(1, sec.px * sc + 0.6);
  let vmax = 0, vals = null, stops = DIV_RGB, label = "";
  if (S.secMode === "stress") { vals = sec.stress; label = "MPa"; }
  if (S.secMode === "strain") { vals = sec.strain.map(v => v * 100); label = "%"; }
  if (vals) for (let i = 0; i < n; i++) if (!sec.cav[i] && vals[i] !== null) vmax = Math.max(vmax, Math.abs(vals[i]));
  vmax = vmax || 1;
  for (let i = 0; i < n; i++) {
    let c;
    if (sec.cav[i]) c = [0.29, 0.64, 1];
    else if (S.secMode === "material") c = hex2rgb(MAT_COLORS[(S.model.materials.findIndex(m => m.name === sec.materials[sec.mat[i]]) + 5) % 5] || "#aaaaaa");
    else if (S.secMode === "fill") { const v = Math.min(1, sec.fill[i] || 0); c = [0.2 + 0.7 * v, 0.2 + 0.7 * v, 0.2 + 0.7 * v]; }
    else c = ramp(stops, (vals[i] ?? 0) / vmax);
    g.fillStyle = sec.cav[i] ? "rgba(74,163,255,0.55)" : rgbCss(c);
    g.fillRect(X(sec.z[i]) - ps / 2, Y(sec.y[i]) - ps / 2, ps, ps);
  }
  // neutral axis (strain = 0)
  if (Math.abs(sec.kappa) > 1e-9) {
    const yn = sec.eps0 / sec.kappa;
    if (yn > y0 && yn < y1) {
      g.strokeStyle = "#f58113"; g.setLineDash([5, 4]); g.lineWidth = 1.2;
      g.beginPath(); g.moveTo(X(z0) - 6, Y(yn)); g.lineTo(X(z1) + 6, Y(yn)); g.stroke(); g.setLineDash([]);
      g.fillStyle = "#f58113"; g.font = "10px Roboto"; g.fillText("neutral axis", X(z0) - 4, Y(yn) - 4);
    }
  }
  // axes labels
  g.fillStyle = "#8a8a8a"; g.font = "10px Roboto";
  g.fillText(`z ${fmt(z0, 1)} … ${fmt(z1, 1)} mm`, 6, H - 6);
  g.save(); g.translate(11, H / 2 + 40); g.rotate(-Math.PI / 2); g.fillText(`y (bending) ${fmt(y0, 1)} … ${fmt(y1, 1)}`, 0, 0); g.restore();
  // colour bar
  if (vals) {
    const bx = W - 30, by = 16, bh = H - 40;
    for (let j = 0; j < bh; j++) { g.fillStyle = rgbCss(ramp(stops, 1 - 2 * j / bh)); g.fillRect(bx, by + j, 10, 1); }
    g.strokeStyle = "#111"; g.strokeRect(bx, by, 10, bh);
    g.fillStyle = "#bdbdbd"; g.textAlign = "right";
    g.fillText(`+${fmt(vmax, vmax < 10 ? 2 : 1)}`, bx + 12, by - 4); g.fillText(`−${fmt(vmax, vmax < 10 ? 2 : 1)}`, bx + 12, by + bh + 11);
    g.fillText(label, bx - 3, by + bh / 2); g.textAlign = "left";
  }
}

// ====================================================================== entity tree
const ICONS = {
  model: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2 3 7v10l9 5 9-5V7zm0 2.3L18.7 8 12 11.7 5.3 8zM5 9.7l6 3.3v6.7l-6-3.3zm8 10V13l6-3.3v6.7z"/></svg>',
  link: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="9" width="16" height="6" rx="1"/></svg>',
  clamp: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><path d="M4 18h16v3H4zM7 4h10v12H7z" opacity=".85"/></svg>',
  tendon: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 21c0-8 3-14 12-17"/></svg>',
  cavity: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="12" r="7" opacity=".7"/></svg>',
  mat: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><path d="M12 3a9 9 0 1 0 0 18c1 0 1.6-.8 1.6-1.6 0-.5-.2-.8-.5-1.2-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5C21 6.6 17 3 12 3zM6.5 12a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm3-4a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm5 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm3 4a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z"/></svg>',
  limit: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><path d="M1 21h22L12 2zm12-3h-2v-2h2zm0-4h-2v-4h2z"/></svg>',
};
const treeOpen = { root: true, body: true, limits: true, mats: false, voids: false };
function regionUtil(reg) {
  if (!S.frames.length) return null;
  const f = S.frames[nearestStep()];
  let u = 0;
  for (let k = 0; k < V.nSeg; k++) { const e = V.segElem[k]; if (e >= reg.elems[0] && e <= reg.elems[reg.elems.length - 1]) u = Math.max(u, f.u[k]); }
  return u;
}
function renderTree() {
  const m = S.model, el = $("#tree");
  if (!m) { el.innerHTML = `<div class="empty-note">No model.</div>`; return; }
  const node = (id, depth, icon, label, meta = "", opts = {}) => {
    const hasKids = opts.kids !== undefined;
    const open = hasKids && treeOpen[id];
    return `<div class="tnode${opts.sel ? " sel" : ""}" data-node="${id}" ${opts.data || ""} style="padding-left:${6 + depth * 14}px">
      <span class="caret">${hasKids ? (open ? "▼" : "▶") : ""}</span>${opts.dot !== undefined ? `<span class="dot" data-dot="${opts.dot}"></span>` : ""}${ICONS[icon] || ""}<span class="lbl">${esc(label)}</span><span class="meta">${esc(meta)}</span></div>` +
      (hasKids ? `<div class="tchildren${open ? "" : " closed"}">${opts.kids}</div>` : "");
  };
  let body = "";
  const regs = m.regions;
  regs.forEach((r, i) => {
    const lbl = r.kind.replace(/\s*@.*/, "");
    const isSel = S.selRegion && S.selRegionId === i;
    body += node("reg" + i, 2, "link", lbl, `${fmt(r.s0, 1)}–${fmt(r.s1, 1)}`, { data: `data-region="${i}"`, sel: isSel, dot: i });
  });
  let kids = "";
  kids += node("clamp", 1, "clamp", "base clamp", m.clamp_length > 0 ? `${fmt(m.clamp_length, 1)} mm` : "fixed");
  kids += node("body", 1, "link", "body", `${regs.length} features`, { kids: body });
  if (m.type === "tdcr") kids += node("tendon", 1, "tendon", "tendon", `μ ${fmt((m.settings.tendons || {}).friction_mu ?? NaN, 2)}`);
  const voids = m.voids || [];
  if (voids.length) kids += node("voids", 1, "cavity", m.type_info ? m.type_info.void_label : "voids", `${voids.length}`,
    { kids: voids.map((v, i) => node("void" + i, 2, "cavity", v.kind, `${fmt(v.s0, 1)}–${fmt(v.s1, 1)} · ${fmt(v.area, 1)} mm²`)).join("") });
  kids += node("mats", 1, "mat", "materials", `${m.materials.length}`, {
    kids: m.materials.map((mt, i) => `<div class="tnode" style="padding-left:${6 + 2 * 14}px"><span class="caret"></span><span class="dot" style="background:${MAT_COLORS[i % 5]}"></span><span class="lbl">${esc(mt.name)}</span><span class="meta">${esc(mt.family)}</span></div>`).join("")
  });
  if (S.sweep) {
    const lims = Object.entries(S.sweep.limits).sort((a, b) => a[1].load - b[1].load);
    kids += node("limits", 1, "limit", "limits", `${lims.length}`, {
      kids: lims.map(([k, L]) => `<div class="tnode" data-limit="${k}" style="padding-left:${6 + 2 * 14}px"><span class="caret"></span><span class="dot" style="background:${modeColor(k)}"></span><span class="lbl">${esc(L.label)}</span><span class="meta">${fmt(L.load, 1)} ${S.sweep.unit}</span></div>`).join("")
    });
  }
  el.innerHTML = node("root", 0, "model", m.name, m.type, { kids });
  $$(".tnode", el).forEach(n => n.onclick = ev => {
    const id = n.dataset.node;
    if (n.dataset.limit) { gotoLimit(n.dataset.limit); return; }
    if (id && treeOpen[id] !== undefined && ev.target.classList.contains("caret")) { treeOpen[id] = !treeOpen[id]; renderTree(); return; }
    if (n.dataset.region !== undefined) {
      const r = m.regions[+n.dataset.region];
      const ks = []; for (let k = 0; k < V.nSeg; k++) { const e = V.segElem[k]; if (e >= r.elems[0] && e <= r.elems[r.elems.length - 1]) ks.push(k); }
      // inspect the most loaded slice of the region
      let best = ks[Math.floor(ks.length / 2)];
      if (S.frames.length) { const f = S.frames[nearestStep()]; best = ks.reduce((a, b) => f.u[b] > f.u[a] ? b : a, ks[0]); }
      S.selRegionId = +n.dataset.region;
      select(best, ks);
      return;
    }
    if (id && treeOpen[id] !== undefined) { treeOpen[id] = !treeOpen[id]; renderTree(); return; }
    if (id === "root") { S.selRegionId = null; select(null); }
  });
  updateTreeDots();
}
function updateTreeDots() {
  if (!S.model) return;
  $$("[data-dot]").forEach(d => {
    const u = regionUtil(S.model.regions[+d.dataset.dot]);
    d.style.background = u === null ? "#666" : rgbCss(ramp(UTIL_RGB, u));
    d.title = u === null ? "" : `max utilisation ${fmt(u, 2)}`;
  });
}
function gotoLimit(key) {
  const L = S.sweep && S.sweep.limits[key];
  if (!L) return;
  const loads = S.sweep.loads;
  let t = loads.length - 1;
  for (let i = 1; i < loads.length; i++) if (loads[i] >= L.load) { t = i - 1 + (L.load - loads[i - 1]) / (loads[i] - loads[i - 1] || 1); break; }
  setPlaying(false);
  setStep(t);
  if (L.s !== undefined && L.s !== null && isFinite(L.s)) {
    let k = 0, d = 1e9; for (let j = 0; j < V.nSeg; j++) { const dd = Math.abs(V.segMid[j] - L.s); if (dd < d) { d = dd; k = j; } }
    S.selRegionId = null; select(k, null);
  }
}

// ====================================================================== plots
const vlines = {
  id: "vlines",
  afterDatasetsDraw(chart) {
    const o = chart.options.plugins.vlines; if (!o) return;
    const { ctx, chartArea: a, scales: { x, y } } = chart;
    ctx.save();
    for (const L of o.lines || []) {
      const px = x.getPixelForValue(L.x); if (px < a.left - 1 || px > a.right + 1) continue;
      ctx.strokeStyle = L.color; ctx.lineWidth = L.width || 1; ctx.setLineDash(L.dash || [4, 3]);
      ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
      if (L.label) { ctx.setLineDash([]); ctx.fillStyle = L.color; ctx.font = "10px Roboto"; ctx.save(); ctx.translate(px - 3, a.top + 4); ctx.rotate(Math.PI / 2); ctx.fillText(L.label, 0, 0); ctx.restore(); }
    }
    for (const L of o.hlines || []) {
      const py = y.getPixelForValue(L.y); if (py < a.top || py > a.bottom) continue;
      ctx.strokeStyle = L.color; ctx.lineWidth = 1; ctx.setLineDash(L.dash || [5, 4]);
      ctx.beginPath(); ctx.moveTo(a.left, py); ctx.lineTo(a.right, py); ctx.stroke();
    }
    ctx.restore();
  },
};
const P = {};
function initCharts() {
  Chart.register(vlines);
  Chart.defaults.color = "#a8a8a8";
  Chart.defaults.borderColor = "#3a3a3a";
  Chart.defaults.font.family = "Roboto, Segoe UI, sans-serif";
  Chart.defaults.font.size = 11;
  const base = (xl, yl) => ({
    animation: false, responsive: true, maintainAspectRatio: false, parsing: false, normalized: true,
    interaction: { mode: "nearest", intersect: false },
    scales: { x: { type: "linear", title: { display: true, text: xl }, grid: { color: "#353535" } },
              y: { title: { display: true, text: yl }, grid: { color: "#353535" } } },
    plugins: { legend: { labels: { boxWidth: 10, boxHeight: 10, padding: 6 } }, vlines: { lines: [], hlines: [] },
               tooltip: { backgroundColor: "rgba(20,20,20,.95)", borderColor: "#555", borderWidth: 1 } },
    elements: { point: { radius: 0, hoverRadius: 3 }, line: { borderWidth: 1.6, tension: 0 } },
  });
  P.la = new Chart($("#chLA"), { type: "line", data: { datasets: [] }, options: base("load", "tip angle [°]") });
  P.u = new Chart($("#chU"), { type: "line", data: { datasets: [] }, options: base("load", "utilisation") });
  P.s = new Chart($("#chS"), { type: "line", data: { datasets: [] }, options: base("arc length s [mm]", "utilisation") });
  const shortLabels = ch => { const g = Chart.defaults.plugins.legend.labels.generateLabels;
    ch.options.plugins.legend.labels.generateLabels = c => g(c).map(l => ({ ...l, text: l.text.length > 18 ? l.text.slice(0, 17) + "…" : l.text })); };
  [P.la, P.u, P.s].forEach(shortLabels);
  P.la.options.plugins.legend.position = "bottom"; P.u.options.plugins.legend.position = "right"; P.s.options.plugins.legend.display = false;
  const clickStep = (ch, e) => {
    if (!S.sweep) return;
    const v = ch.scales.x.getValueForPixel(e.native.offsetX), L = S.sweep.loads;
    let t = 0; for (let i = 1; i < L.length; i++) if (L[i] >= v) { t = i - 1 + (v - L[i - 1]) / (L[i] - L[i - 1] || 1); break; } else t = i;
    setPlaying(false); setStep(t);
  };
  P.la.options.onClick = e => clickStep(P.la, e);
  P.u.options.onClick = e => clickStep(P.u, e);
  P.s.options.onClick = e => {
    if (!S.model) return;
    const v = P.s.scales.x.getValueForPixel(e.native.offsetX);
    let k = 0, d = 1e9; for (let j = 0; j < V.nSeg; j++) { const dd = Math.abs(V.segMid[j] - v); if (dd < d) { d = dd; k = j; } }
    S.selRegionId = null; select(k, null);
  };
}
function drawPlots() {
  const sw = S.sweep;
  const unit = sw ? sw.unit : (S.model ? S.model.load_unit : "");
  const xl = sw ? `${sw.load_name} [${unit}]` : `load [${unit}]`;
  P.la.options.scales.x.title.text = xl; P.u.options.scales.x.title.text = xl;
  const ds = [];
  if (sw) ds.push({ label: "model", data: sw.loads.map((x, i) => ({ x, y: sw.angles[i] })), borderColor: "#4aa3ff", backgroundColor: "#4aa3ff", pointRadius: 2 });
  if (S.measured && S.measured.length) ds.push({ label: "test print", data: S.measured, showLine: false, borderColor: "#f2f2f2", backgroundColor: "transparent", pointStyle: "rect", pointRadius: 4, borderWidth: 1.2 });
  if (S.calib) ds.push({ label: `calibrated (RMS ${fmt(S.calib.rms_after, 1)}°)`, data: S.calib.loads.map((x, i) => ({ x, y: S.calib.pred_after[i] })), borderColor: "#f58113", borderDash: [5, 3], backgroundColor: "#f58113", pointRadius: 2 });
  P.la.data.datasets = ds;
  const lines = [];
  if (sw) for (const [k, L] of Object.entries(sw.limits)) if (L.kind !== "actuator") lines.push({ x: L.load, color: modeColor(k), label: (L.label || k).split(" (")[0] });
  P.la.options.plugins.vlines.lines = lines;
  P.u.data.datasets = sw ? Object.entries(sw.curves).filter(([, v]) => Math.max(...v.map(x => x ?? 0)) > 0.005).map(([m, v]) => ({
    label: sw.mode_labels[m] || m, data: sw.loads.map((x, i) => ({ x, y: v[i] })), borderColor: modeColor(m), backgroundColor: modeColor(m) })) : [];
  P.u.options.plugins.vlines.hlines = [{ y: 1, color: "#e5484d" }];
  P.u.options.plugins.vlines.lines = [];
  $("#phLA").textContent = sw && sw.governing ? `max usable ${fmt(sw.limits[sw.governing].angle, 1)}° @ ${fmt(sw.limits[sw.governing].load, 2)} ${unit}` : "";
  updateStepMarkers();
}
function updateStepMarkers() {
  if (!S.sweep) { P.la.update("none"); P.u.update("none"); return; }
  const i = nearestStep(), x = S.sweep.loads[i];
  const cur = { x, color: "#f58113", width: 1.2, dash: [] };
  P.la.options.plugins.vlines.lines = P.la.options.plugins.vlines.lines.filter(l => !l.cur).concat([{ ...cur, cur: true }]);
  P.u.options.plugins.vlines.lines = [{ ...cur, cur: true }];
  P.la.update("none"); P.u.update("none");
}
async function fetchAlong() {
  if (!S.sweep) return;
  try { S.along = await api(`/api/along?step=${nearestStep()}`); drawAlong(); } catch (e) { /* ignore */ }
}
function drawAlong() {
  const a = S.along; if (!a) return;
  P.s.data.datasets = Object.entries(a.util).map(([m, u]) => ({
    label: S.sweep.mode_labels[m] || m, data: a.s.map((x, i) => ({ x, y: u[i] })), borderColor: modeColor(m), backgroundColor: modeColor(m), borderWidth: 1.3 }));
  P.s.options.plugins.vlines.hlines = [{ y: 1, color: "#e5484d" }];
  P.s.options.plugins.vlines.lines = S.sel !== null ? [{ x: V.segMid[S.sel], color: "#f58113", dash: [], width: 1.2 }] : [];
  P.s.options.plugins.legend.display = true; P.s.options.plugins.legend.position = "right";
  $("#phS").textContent = `@ ${fmt(a.load, 2)} ${S.sweep.unit}`;
  P.s.update("none");
}

// ====================================================================== model load / run
async function loadModel(path, autoRun = true) {
  try {
    setPlaying(false);
    const info = await runJob("/api/load", { path }, `Loading ${path.split("/").pop()}…`);
    applyModel(info);
    renderFiles();
    if (autoRun) await runSweep();
  } catch (e) { toast(e.message); }
}
function applyModel(info) {
  S.model = info; S.sweep = null; S.frames = []; S.step = 0; S.lastInt = -1; S.sel = null; S.selRegion = null; S.section = null; S.along = null; S.calib = null;
  $("#modelChip").innerHTML = `<b>${esc(info.name)}</b> · ${info.is3d ? `3-D, ${info.segments3d.length} segment${info.segments3d.length > 1 ? "s" : ""}` : (info.type_info ? info.type_info.short : info.type)}${info.process && info.process.key !== "fdm" ? " · " + esc(info.process.label) : ""} · ${fmt(info.length, 1)} mm`;
  $("#ctl3d").classList.toggle("hidden", !info.is3d);
  if (info.design) info.design_orig = JSON.parse(JSON.stringify(info.design));
  if (info.is3d && info.dir_axes) {
    const t = `Bending direction around the robot axis: 0° = +${info.dir_axes[0]}, 90° = +${info.dir_axes[1]}` +
      (info.kind === "part" ? " (the part's slice plane, as in the tendon editor)" : "");
    $("#dir3d").title = t; const lb = $('label[for="dir3d"]'); if (lb) lb.title = t;
  }
  if (info.is3d) {
    $("#seg3d").innerHTML = `<option value="">all</option>` + info.segments3d.map((sg, j) => `<option value="${j}">${j + 1} (${fmt(sg.length, 0)} mm)</option>`).join("");
    $("#pl3d").value = 0;
  }
  $("#maxLoad").value = info.default_max; $("#nSteps").value = info.default_steps;
  $("#unitLbl").textContent = info.load_unit; $("#bendLoadH").textContent = `${info.type_info ? info.type_info.actuation : "load"} [${info.load_unit}]`;
  $$(".fricrow").forEach(e => e.classList.toggle("hidden", info.type !== "tdcr"));
  $("#timeline").max = 0; $("#timeline").value = 0;
  buildScene(info);
  renderTree(); renderInspector(); renderSettings(); updateLegend(); updateStats(); drawPlots();
  P.s.data.datasets = []; P.s.update("none");
  $("#runBtn").disabled = false;
  if (info.variant) $("#modelChip").innerHTML = `<b>${esc(info.name)}</b> · <span style="color:var(--accent-2)">${esc(info.variant)}</span>`;
  refreshStudy();
}
async function runSweep() {
  if (!S.model) return;
  try {
    setPlaying(false);
    const opts = S.model.is3d ? { direction: parseFloat($("#dir3d").value) || 0, segment: $("#seg3d").value === "" ? null : parseInt($("#seg3d").value),
                                  payload: parseFloat($("#pl3d").value) || 0 } : null;
    const sw = await runJob("/api/run", { max_load: parseFloat($("#maxLoad").value) || null, steps: parseInt($("#nSteps").value) || null, opts }, "Simulating load sweep…");
    applySweep(sw);
    setStep(0); setPlaying(true);
  } catch (e) { toast(e.message); }
}
function applySweep(sw) {
  S.sweep = sw; S.frames = prepFrames(sw); S.lastInt = -1;
  // strain scale over the sweep
  const b = V.bounds, ya = Math.max(Math.abs(b.ymin), Math.abs(b.ymax));
  let em = 0.01;
  S.frames.forEach(f => { for (let k = 0; k < f.e0.length; k++) em = Math.max(em, Math.abs(f.e0[k]) + Math.abs(f.k[k]) * ya); });
  S.strainMax = em;
  $("#timeline").max = S.frames.length - 1;
  drawPlots(); updateLegend(); renderTree(); renderInspector();
  // fit camera to the whole motion
  fitCamera("reset");
}

// ====================================================================== files + materials
async function loadFiles() {
  try { S.files = await api("/api/files"); renderFiles(); } catch (e) { toast(e.message); }
}
function renderFiles() {
  const groups = {};
  S.files.forEach(f => (groups[f.group] = groups[f.group] || []).push(f));
  const order = ["Example parts", "Uploads", "Parametric designs"];
  const tag = f => f.kind === "sliced" ? "GC" : f.kind === "design" ? "TOML" : f.name.split(".").pop().toUpperCase().slice(0, 4);
  $("#files").innerHTML = order.filter(g => groups[g]).map(g => `<div class="group-h">${g}</div>` + groups[g].map(f =>
    `<div class="file${S.model && S.model.path === f.path ? " active" : ""}" data-path="${esc(f.path)}" title="${esc(f.path)}">
      <span class="fi ${f.kind}">${tag(f)}</span><span class="fname">${esc(f.name)}</span>
      <span class="fmeta">${f.kind === "sliced" ? "sliced" : f.kind === "design" ? "" : "mesh"}</span></div>`).join("")).join("");
  $$("#files .file").forEach(d => d.onclick = () => loadModel(d.dataset.path));
}
async function loadMaterials() {
  try {
    const r = await api("/api/materials");
    S.mats = r.materials; S.packs = r.packs || []; S.processes = r.processes || [];
    $("#matCount").textContent = S.mats.length;
    $("#matlist").innerHTML = S.mats.map(m => `<div class="mrow${m.calibrated ? " cal" : ""}${m.pack ? " pk" : ""}" title="${esc((m.pack ? `From material pack "${m.pack}". ` : "") + (m.source || ""))}"><span>${esc(m.name)}</span><span>${m.E0 !== null ? fmt(m.E0, m.E0 < 1 ? 3 : 1) + " MPa" : ""}</span></div>`).join("");
    setSpecOptions();
    const base = S.mats.filter(m => !m.name.match(/^TPU_\d+A$/) || [60, 70, 80, 85, 90, 95, 98].includes(+m.name.slice(4, -1)) || m.calibrated);
    $("#tenMat").innerHTML = S.mats.map(m => `<option>${esc(m.name)}</option>`).join("");
    if (S.mats.find(m => m.name === "TPU_95A")) $("#tenMat").value = "TPU_95A";
    if (S.model) renderSettings();
  } catch (e) { toast(e.message); }
}
async function uploadFile(file) {
  try {
    setBusy(true, `Uploading ${file.name}…`);
    const r = await fetch("/api/upload", { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file });
    const j = await r.json(); setBusy(false);
    if (j.error) throw new Error(j.error);
    logLine(`Uploaded ${j.name}`);
    await loadFiles();
    if (!/\.csv$/i.test(j.name)) await loadModel(j.path);
  } catch (e) { setBusy(false); toast(e.message); }
}

// ====================================================================== settings
const SPEC = [
  ["part", "Part", [["type", "select", ["tdcr", "pneumatic"]], ["process", "select", ["fdm", "cast"]], ["axis", "select", ["auto", "x", "y", "z"]], ["base", "select", ["min", "max"]],
    ["clamp_length", "num", "mm"], ["slice_thickness", "num", "mm"], ["voxel", "num", "mm"],
    ["print_orientation", "select", ["auto", "vertical", "flat_y", "flat_z"]], ["object", "text"]]],
  ["tendons", "Tendons", [["friction_mu", "num"], ["max_force", "num", "N"], ["antagonist_pretension", "num", "N"],
    ["tip_anchor_thickness", "num", "mm"], ["knot_diameter", "num", "mm"], ["bend_direction", "text"], ["lumen_max_area", "num", "mm²"]], "tdcr"],
  ["pneumatic", "Pneumatic", [["max_pressure_kPa", "num", "kPa"], ["corner_radius", "num", "mm"], ["bend_direction", "text"]], "pneumatic"],
  ["loads", "Loads", [["steps", "int"], ["base_angle_deg", "num", "°"], ["gravity", "bool"]]],
];
// robot types and processes come from the server's registry (packs can add processes)
function setSpecOptions() {
  const part = SPEC.find(s => s[0] === "part")[2];
  const set = (k, vals) => { const f = part.find(x => x[0] === k); if (f && vals && vals.length) f[2] = vals; };
  if (S.types) set("type", S.types.part_types);
  if (S.processes && S.processes.length) set("process", S.processes.map(p => p.key));
}
function renderSettings() {
  const m = S.model, el = $("#settings");
  if (!m) { el.innerHTML = `<div class="empty-note">No model.</div>`; return; }
  let h = "";
  const isPart = m.kind === "part" && m.settings && m.settings.part;
  if (m.type === "tdcr")
    h += `<div class="sbtns" style="margin:0 0 8px"><button class="btn" data-act-link="tendons">Tendon editor…</button>
      <span class="muted" style="font-size:11px">${m.is3d ? `${m.tendons3d.length} tendon(s), ${m.segments3d.length} segment(s)` : "where the tendons run and are tied off"}</span></div>`;
  if (m.design) h += designFormHtml(m);
  if (isPart) {
    const st = m.settings, typ = st.part.type;
    if (m.design) h += `<div class="muted" style="font-size:11px;margin:10px 0 4px">Simulation settings ([simulation.*] in the design file):</div>`;
    h += `<div class="sform">`;
    for (const [sec, title, fields, only] of SPEC) {
      if (only && only !== typ) continue;
      h += `<div class="sh">${title}</div>`;
      for (const [k, kind, extra] of fields) {
        const v = (st[sec] || {})[k];
        const id = `cfg__${sec}__${k}`;
        let inp;
        if (kind === "select") inp = `<select id="${id}">${extra.map(o => `<option${String(v) === o ? " selected" : ""}>${o}</option>`).join("")}</select>`;
        else if (kind === "bool") inp = `<input type="checkbox" id="${id}"${v ? " checked" : ""}>`;
        else if (kind === "text") inp = `<input type="text" id="${id}" value="${esc(v ?? "")}">`;
        else inp = `<input type="number" step="any" id="${id}" value="${v ?? ""}">`;
        h += `<label for="${id}" title="${k}">${k.replace(/_/g, " ")}${kind === "num" && extra ? ` [${extra}]` : ""}</label>${inp}`;
      }
      if (sec === "part") {
        h += `<div class="sh">Materials (extruder → material)</div>`;
        for (const [t, name] of Object.entries(st.materials || {})) {
          const opts = S.mats.map(x => x.name); if (!opts.includes(name)) opts.unshift(name);
          h += `<label>extruder ${esc(t)}</label><select id="cfg__materials__${esc(t)}">${opts.map(o => `<option${o === name ? " selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
        }
      }
    }
    h += `</div>`;
  }
  if (isPart || m.design)
    h += `<div class="sbtns"><button class="btn primary" id="cfgApply">Apply &amp; re-simulate</button><button class="btn" id="cfgRevert">Revert</button></div>
      <div class="muted" style="font-size:11px">Saved to <span style="font-family:var(--mono)">${esc(m.config_path)}</span> (also editable as text below)</div>`;
  else
    h += `<div class="muted" style="font-size:12px;margin-bottom:6px">Edit the TOML below.</div>`;
  const rawOpen = S.compOpen.raw || !(isPart || m.design);
  h += `<div class="comp${rawOpen ? "" : " closed"}" data-comp="raw" style="margin-top:10px;border:1px solid var(--border)"><div class="comp-h"><span class="caret">${rawOpen ? "▼" : "▶"}</span>Raw TOML<span class="badge">${esc((m.config_path || "").split("/").pop())}</span></div>
    <div class="comp-b"><textarea id="rawToml" rows="22" spellcheck="false">${esc(m.config_text || "")}</textarea>
    <div class="sbtns"><button class="btn primary" id="rawSave">Save &amp; reload</button></div></div></div>`;
  el.innerHTML = h;
  const rawH = $(".comp-h", el.querySelector('[data-comp="raw"]'));
  rawH.onclick = () => { const c = rawH.parentElement; c.classList.toggle("closed"); S.compOpen.raw = !c.classList.contains("closed"); rawH.querySelector(".caret").textContent = S.compOpen.raw ? "▼" : "▶"; };
  $("#rawSave").onclick = async () => {
    try { await api("/api/config", { text: $("#rawToml").value }); logLine(`Saved ${m.config_path}`); await loadModel(m.path); } catch (e) { toast(e.message); }
  };
  $$("[data-act-link]", el).forEach(a => a.onclick = e => { e.preventDefault(); doAction(a.dataset.actLink); });
  if (m.design) wireDesignForm(m, renderSettings);
  if ($("#cfgApply")) {
    $("#cfgRevert").onclick = () => { if (m.design) m.design = JSON.parse(JSON.stringify(m.design_orig || m.design)); renderSettings(); };
    $("#cfgApply").onclick = async () => {
      const patch = m.design ? designPatch({ design: m.design_orig || m.design }) : {};
      $$("[id^=cfg__]", el).forEach(i => {
        const [, sec, k] = i.id.split("__");
        const spec = (SPEC.find(s => s[0] === sec) || [0, 0, []])[2].find(f => f[0] === k);
        let v;
        if (i.type === "checkbox") v = i.checked;
        else if (i.type === "number") { if (i.value === "") return; v = spec && spec[1] === "int" ? parseInt(i.value) : parseFloat(i.value); }
        else v = i.value;
        const old = sec === "materials" ? (m.settings.materials || {})[k] : (m.settings[sec] || {})[k];
        if (old === v || (typeof old === "number" && typeof v === "number" && Math.abs(old - v) < 1e-12)) return;
        (patch[sec] = patch[sec] || {})[k] = v;
      });
      if (!Object.keys(patch).length) { toast("No changes.", true); return; }
      try { await api("/api/config", { patch }); logLine(`Updated ${m.config_path}: ${JSON.stringify(patch)}`); await loadModel(m.path); } catch (e) { toast(e.message); }
    };
  }
}

// ====================================================================== test data tables
function addRow(tableId, vals = []) {
  const t = $("#" + tableId), cols = t.dataset.cols.split(","), tb = t.tBodies[0];
  const tr = document.createElement("tr");
  tr.innerHTML = cols.map((c, i) => `<td><input type="number" step="any" value="${vals[i] ?? ""}"></td>`).join("") + `<td class="x"><button class="icon-btn" title="Remove">✕</button></td>`;
  tr.querySelector("button").onclick = () => { tr.remove(); onTableChange(tableId); };
  tr.querySelectorAll("input").forEach(i => i.oninput = () => onTableChange(tableId));
  tb.appendChild(tr);
}
function tableRows(tableId) {
  return [...$("#" + tableId).tBodies[0].rows].map(r => [...r.querySelectorAll("input")].map(i => i.value === "" ? null : parseFloat(i.value)))
    .filter(r => r.every(v => v !== null && isFinite(v)));
}
function setTable(tableId, rows) { $("#" + tableId).tBodies[0].innerHTML = ""; rows.forEach(r => addRow(tableId, r)); if (!rows.length) addRow(tableId); onTableChange(tableId); }
function onTableChange(tableId) {
  if (tableId !== "bendTable") return;
  S.measured = tableRows("bendTable").map(([x, y]) => ({ x, y: Math.abs(y) }));
  drawPlots();
}
function parseCsv(text) {
  const lines = text.split(/\r?\n/).map(l => l.trim()).filter(l => l && !l.startsWith("#"));
  if (!lines.length) return { header: [], rows: [] };
  const split = l => l.split(/[,;\t]/).map(s => s.trim());
  let header = split(lines[0]), start = 1;
  if (header.every(h => h !== "" && isFinite(+h))) { header = []; start = 0; }
  const rows = lines.slice(start).map(split);
  return { header: header.map(h => h.toLowerCase()), rows };
}
function importCsvInto(tableId, text) {
  const { header, rows } = parseCsv(text);
  const t = $("#" + tableId), cols = t.dataset.cols.split(",");
  const pick = (names) => { for (const n of names) { const i = header.indexOf(n); if (i >= 0) return i; } return -1; };
  let idx;
  if (tableId === "bendTable") {
    idx = [pick(["tendon_force_n", "force_n", "pressure_kpa", "load"]), pick(["angle_deg", "tip_angle_deg", "angle"])];
    const di = pick(["direction"]);
    const out = rows.filter(r => di < 0 || (r[di] || "load").toLowerCase() !== "unload");
    setTable(tableId, out.map(r => idx.map((i, j) => r[i >= 0 ? i : j])));
    return;
  }
  if (tableId === "tenTable") {
    let si = pick(["strain"]), pct = false;
    if (si < 0) { si = pick(["strain_pct", "strain_%", "elongation_pct"]); pct = si >= 0; }
    const sti = pick(["stress_mpa", "stress"]);
    setTable(tableId, rows.map(r => [pct ? +r[si] / 100 : r[si >= 0 ? si : 0], r[sti >= 0 ? sti : 1]]));
    return;
  }
  setTable(tableId, rows.map(r => cols.map((c, j) => r[j])));
}
function initTestData() {
  $$(".tdnav button[data-td]").forEach(b => b.onclick = () => {
    $$(".tdnav button[data-td]").forEach(x => x.classList.toggle("active", x === b));
    $$(".tdpage").forEach(p => p.classList.toggle("active", p.dataset.tdp === b.dataset.td));
  });
  ["bendTable", "tenTable", "bondTable", "creepTable"].forEach(t => addRow(t));
  $("#creepExample").onclick = async () => {
    try {
      importCsvInto("creepTable", await (await fetch("/test_data/examples/creep_hold_example.csv")).text());
      $("#creepLoad").value = 18;
      toast("Example: notched TDCR (designs/tdcr_notched_tpu95.toml) held at 18 N.", true);
    } catch (e) { toast(e.message); }
  };
  $("#creepFit").onclick = async () => {
    if (!S.model) return toast("Open the printed robot's file first.");
    const rows = tableRows("creepTable"), load = parseFloat($("#creepLoad").value);
    if (!(load > 0)) return toast("Enter the held load.");
    if (rows.length < 3) return toast("Enter at least three (time, angle) readings.");
    try {
      const r = await runJob("/api/calibrate/creep", { rows, load, tag: $("#creepTag").value || "myprint" }, "Fitting creep rate…");
      $("#creepRes").innerHTML = `Saved <b>${esc(r.material)}</b>: creep rate <b>${fmt(r.creep_C, 4)}</b> per decade (drift RMS ${fmt(100 * r.rms, 1)} %). Select it as material to use it.`;
      loadMaterials();
    } catch (e) { toast(e.message); }
  };
  $("#fatFit").onclick = async () => {
    if (!S.model) return toast("Open the model of the robot that was cycled first.");
    const load = parseFloat($("#fatLoad").value), cycles = parseFloat($("#fatCycles").value);
    if (!(load > 0) || !(cycles > 0)) return toast("Enter the peak load and the cycles to failure.");
    try {
      const r = await runJob("/api/calibrate/fatigue", { load, cycles, tag: $("#fatTag").value || "myprint" }, "Calibrating fatigue…");
      $("#fatRes").innerHTML = `Saved <b>${esc(r.material)}</b> (model predicted ${fmtCycles(r.predicted)} at ${esc(r.where)}). Select it as material to use it.`;
      loadMaterials();
    } catch (e) { toast(e.message); }
  };
  $$("[data-addrow]").forEach(b => b.onclick = () => addRow(b.dataset.addrow));
  $$("[data-clear]").forEach(b => b.onclick = () => setTable(b.dataset.clear, []));
  let csvTarget = null;
  $$("[data-import]").forEach(b => b.onclick = () => { csvTarget = b.dataset.import; $("#csvInput").value = ""; $("#csvInput").click(); });
  $("#csvInput").onchange = async e => { const f = e.target.files[0]; if (f && csvTarget) importCsvInto(csvTarget, await f.text()); };
  $("#bendExample").onclick = async () => {
    try {
      const url = S.model && S.model.type === "pneumatic" ? null : "/test_data/examples/bend_tdcr_tpu95_example.csv";
      if (!url) { toast("The bundled example is for the TDCR (tdcr_tpu95.gcode.3mf).", true); return; }
      importCsvInto("bendTable", await (await fetch(url)).text());
    } catch (e) { toast(e.message); }
  };
  $("#bendFit").onclick = async () => {
    const rows = tableRows("bendTable");
    if (!S.model) return toast("Open the printed robot's file first.");
    if (rows.length < 2) return toast("Enter at least two (load, angle) points.");
    try {
      const r = await runJob("/api/calibrate/bending", { rows, tag: $("#bendTag").value || "myprint", fit_friction: S.model.type === "tdcr" && $("#bendMu").checked }, "Fitting model to bend test…");
      S.calib = r; drawPlots();
      $("#bendRes").innerHTML = `<div>Saved material <b>${esc(r.material)}</b>: stiffness × <b>${fmt(r.modulus_scale, 3)}</b>` +
        (r.friction_mu !== undefined ? `, tendon friction μ = <b>${fmt(r.friction_mu, 3)}</b>` : "") +
        `<br>RMS error <b>${fmt(r.rms_before, 1)}°</b> → <b class="ok">${fmt(r.rms_after, 1)}°</b></div>` +
        (S.model.kind === "part" ? `<div class="row-btns" style="margin-top:6px"><button class="btn small primary" id="useCal">Use in this model &amp; re-simulate</button></div>` : `<div style="margin-top:4px">Set <code>${esc(r.material)}</code> as material in the design file (Settings → Raw TOML).</div>`);
      if ($("#useCal")) $("#useCal").onclick = async () => {
        const base = r.material.split("@")[0], patch = { materials: {} };
        for (const [k, v] of Object.entries(S.model.settings.materials || {})) if (String(v).split("@")[0] === base) patch.materials[k] = r.material;
        if (r.friction_mu !== undefined) patch.tendons = { friction_mu: +r.friction_mu.toFixed(4) };
        try { await api("/api/config", { patch }); await loadMaterials(); await loadModel(S.model.path); } catch (e) { toast(e.message); }
      };
      loadMaterials();
    } catch (e) { toast(e.message); }
  };
  $("#tenFit").onclick = async () => {
    const rows = tableRows("tenTable");
    if (rows.length < 3) return toast("Enter the stress–strain curve (≥ 3 points, last = break).");
    try {
      const r = await runJob("/api/calibrate/tensile", { rows, material: $("#tenMat").value, tag: $("#tenTag").value || "myprint", orientation: $("#tenOri").value }, "Calibrating material…");
      $("#tenRes").innerHTML = `Saved <b>${esc(r.material)}</b>. Select it in Settings → Materials.`;
      loadMaterials();
    } catch (e) { toast(e.message); }
  };
  $("#failFit").onclick = async () => {
    if (!S.model) return toast("Open the model of the robot that failed first.");
    const load = parseFloat($("#failLoad").value);
    if (!(load > 0)) return toast("Enter the load at which the print failed.");
    try {
      const r = await runJob("/api/calibrate/failure", { load, mode: $("#failMode").value, tag: $("#failTag").value || "myprint" }, "Calibrating failure capacity…");
      $("#failRes").innerHTML = `Saved <b>${esc(r.material)}</b>. Select it in Settings → Materials.`;
      loadMaterials();
    } catch (e) { toast(e.message); }
  };
  $("#bondFit").onclick = async () => {
    const values = tableRows("bondTable").map(r => r[0]);
    if (!values.length) return toast("Enter at least one bond strength.");
    try {
      const r = await runJob("/api/calibrate/interface", { values, soft: $("#bondSoft").value, stiff: $("#bondStiff").value }, "Saving bond strength…");
      $("#bondRes").innerHTML = `Saved interface <b>${esc(r.interface)}</b> (mean ${fmt(values.reduce((a, b) => a + b, 0) / values.length, 2)} MPa).`;
    } catch (e) { toast(e.message); }
  };
}

// ====================================================================== chrome: menus, tabs, splitters, keys
function doAction(a) {
  switch (a) {
    case "upload": $("#fileInput").click(); break;
    case "reload": if (S.model) loadModel(S.model.path); break;
    case "run": runSweep(); break;
    case "play": setPlaying(!S.playing); break;
    case "first": setPlaying(false); setStep(0); break;
    case "limit": if (S.sweep && S.sweep.governing) gotoLimit(S.sweep.governing); break;
    case "view-reset": fitCamera("reset"); break;
    case "view-front": fitCamera("front"); break;
    case "view-side": fitCamera("side"); break;
    case "view-top": fitCamera("top"); break;
    case "report": (async () => {
      try {
        const r = await runJob("/api/report", {}, "Writing report…");
        logLine(`Report: ${r.report}`); toast(`Report written to ${r.report}`, true);
        window.open("/" + r.folder + "/" + r.report.split("/").pop(), "_blank");
      } catch (e) { toast(e.message); }
    })(); break;
    case "stl": (async () => {
      try { const r = await runJob("/api/export_stl", {}, "Exporting STL…"); toast(`Exported: ${r.files.join(", ")}`, true); } catch (e) { toast(e.message); }
    })(); break;
    case "pack-import": $("#packInput").click(); break;
    case "pack-export": showPackExport(); break;
    case "packs": showPacks(); break;
    case "tendons": showTendonEditor(); break;
    case "new-design": showNewDesign(); break;
    case "validation": showValidation(); break;
    case "creep": showCreep(); break;
    case "workspace": showWorkspace(); break;
    case "design": showDesign(); break;
    case "keys": openModal("Keyboard & mouse", KEYS_HTML); break;
    case "docs": window.open("/docs/USER_GUIDE.md", "_blank"); break;
    case "tutorials": window.open("/docs/TUTORIALS.md", "_blank"); break;
    case "docs-files": window.open("/docs/DESIGN_FILES.md", "_blank"); break;
    case "docs-examples": window.open("/examples/README.md", "_blank"); break;
    case "shortcut": (async () => {
      try {
        const r = await api("/api/shortcut", {});
        toast(r.created.length ? "Added SoftRobot Sim to the desktop and Start menu" : "No shortcuts created", true);
        r.created.forEach(p => logLine(`Shortcut: ${p}`));
      } catch (e) { toast(e.message); }
    })(); break;
    case "about": openModal("About SoftRobot Sim", ABOUT_HTML); break;
    case "help":
      openModal("Getting started", $("#vpEmpty .welcome").outerHTML); wireWelcome($("#modalBody"));
      selectTab("bottom", "console");
      ["", "How to use SoftRobot Sim",
       "  1. Pick a file in the Resource Browser (best: a sliced .gcode.3mf from Bambu Studio / OrcaSlicer) or drop one onto it.",
       "  2. The load sweep runs automatically; use ▶ / the timeline to scrub the bending, colour by utilisation to see where it will fail.",
       "  3. Click the robot (or a feature in the Entity Tree) to inspect that cross-section: stresses, neutral axis, failure modes.",
       "  4. Settings tab: robot type, clamp length, materials per extruder, load range → Apply & re-simulate.",
       "  5. Test-print data: enter bend tests, tensile coupons, failures or bond tests to calibrate the material models.",
       "  Mouse: left-drag orbit · right-drag pan · wheel zoom.  Keys: Space play, ←/→ step, 1/2/3 views, R reset, L governing limit.", ""].forEach(logLine);
      break;
  }
}
// ---------------------------------------------------------------- modal dialogs (Help menu)
const KEYS_HTML = `<table class="dtable keys">
  <tr><td><kbd>Left-drag</kbd></td><td>orbit</td></tr><tr><td><kbd>Right-drag</kbd></td><td>pan</td></tr>
  <tr><td><kbd>Wheel</kbd></td><td>zoom</td></tr><tr><td><kbd>Click</kbd></td><td>inspect that cross-section</td></tr>
  <tr><td><kbd>Space</kbd></td><td>play / pause the load sweep</td></tr><tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>previous / next load step</td></tr>
  <tr><td><kbd>Home</kbd></td><td>first step</td></tr><tr><td><kbd>L</kbd></td><td>jump to the governing limit (first failure)</td></tr>
  <tr><td><kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd></td><td>front / side / top view</td></tr><tr><td><kbd>R</kbd></td><td>reset camera</td></tr>
  <tr><td><kbd>Ctrl+Enter</kbd></td><td>run the load sweep</td></tr><tr><td><kbd>Ctrl+O</kbd></td><td>open a file</td></tr>
  <tr><td><kbd>F5</kbd></td><td>reload the model (after editing its .toml)</td></tr><tr><td><kbd>?</kbd></td><td>this list</td></tr>
  <tr><td><kbd>Esc</kbd></td><td>clear selection / close dialog</td></tr></table>`;
const ABOUT_HTML = `<p><b>SoftRobot Sim</b> is a design-analysis tool for 3-D printed TPU continuum robots, both tendon-driven (TDCR) and pneumatic.
  It reads the sliced file, so infill, walls and multi-material regions are simulated as printed.</p>
  <p class="muted">Model: extensible Cosserat rod (planar, and spatial with torsion for multi-segment 3-D robots) with fibre sections, hyperelastic TPU and elastoplastic PLA/PETG. Tendons and pressure are follower loads, with capstan friction and
  integrated gap-closure contact. Failure is checked as layer-line separation, tearing, rupture, TPU↔PLA debond, and chamber walls and corners. Fatigue life (crack growth / stress–life) and creep (log-time) are estimated; inverse design searches geometry or print settings for a target.</p>
  <p class="muted">Results are design estimates. Accuracy depends on the material values: calibrate them from a bend test of your own print. See <a href="#" data-act-link="validation">Validation &amp; accuracy</a>.</p>
  <p class="muted">Units: mm · N · MPa (pressure in kPa).</p>`;
// ---------------------------------------------------------------- creep / workspace / inverse design dialogs
function curLoad() {
  if (!S.sweep) return null;
  const i = nearestStep(); return S.sweep.loads[i];
}
function showCreep() {
  if (!S.model) return toast("Open a model first.");
  const unit = S.model.load_unit, L0 = curLoad() || S.model.default_max * 0.5;
  openModal("Creep under a held load", `<p class="muted">TPU keeps bending while a load is held (viscoelastic creep). This re-solves the robot with the material softened to its state after each hold time (log-time law; rate <code>creep_C</code> per decade, a placeholder until you fit a hold test in Test-print data → Creep hold test).</p>
    <div class="tdform" style="grid-template-columns:auto 1fr;max-width:340px"><label>Held load [${unit}]</label><input type="number" id="crLoad" step="any" value="${fmt(L0, 3)}"></div>
    <div class="row-btns" style="margin:8px 0"><button class="btn primary" id="crRun">Simulate hold</button></div><div id="crOut"></div>`);
  $("#crRun").onclick = async () => {
    const load = parseFloat($("#crLoad").value);
    if (!(load > 0)) return toast("Enter the held load.");
    closeModal();
    try {
      const r = await runJob("/api/creep", { load }, "Simulating creep…");
      openModal("Creep under a held load", `<p>Held at <b>${fmt(r.load, 3)} ${r.unit}</b>. Creep rates: ${r.materials.map(m => `${esc(m.name)} ${fmt(m.creep_C, 3)}/decade`).join(", ")}.</p>
        <table class="dtable"><thead><tr><th>hold time</th><th>tip angle [°]</th><th>drift [°]</th><th>max util</th><th>governing</th></tr></thead><tbody>` +
        r.rows.map(x => `<tr><td>${x.label}</td><td>${x.ok ? fmt(x.angle, 1) : "–"}</td><td>${x.drift_deg !== null ? "+" + fmt(x.drift_deg, 1) : "–"}</td><td>${x.util !== undefined ? fmt(x.util, 2) : "–"}</td><td>${esc(x.governing_label || "")}</td></tr>`).join("") +
        `</tbody></table><p class="muted" style="margin-top:8px">Not modelled: recovery after unloading, loading/unloading hysteresis, first-cycle (Mullins) softening.</p>`);
    } catch (e) { toast(e.message); }
  };
}
// worker processes the server uses for independent poses (softrobot_sim/parallel.py: cores - 1, at most 8)
const WS_CORES = Math.max(1, Math.min(8, (navigator.hardwareConcurrency || 2) - 1));
function showWorkspace() {
  if (!S.model || !S.model.is3d) return toast("The workspace map needs a 3-D / multi-segment design (e.g. designs/tdcr3d_two_segment.toml).", true);
  openModal("Workspace & payload map", `<p class="muted">Random bending directions and forces for every segment (plus the extremes) are simulated. Every tip position is coloured by how close the robot is to failing. With a payload, each pose is solved again with the payload to map the tip stiffness.</p>
    <div class="tdform" style="grid-template-columns:auto 1fr;max-width:340px"><label>Samples</label><input type="number" id="wsN" value="${S.model.samples_default}" min="10" max="2000">
    <label>Payload [g]</label><input type="number" id="wsP" value="${S.model.payload_default}" min="0" step="5"></div>
    <p class="muted">Roughly 1.5 s per pose (3 s with a payload), shared over ${WS_CORES} CPU cores: about ${fmt((S.model.samples_default * (S.model.payload_default ? 3 : 1.5) / WS_CORES + 5) / 60, 1)} min for ${S.model.samples_default} poses.</p>
    <div class="row-btns" style="margin:8px 0"><button class="btn primary" id="wsRun">Map workspace</button></div>`);
  $("#wsRun").onclick = async () => {
    const samples = parseInt($("#wsN").value), payload = parseFloat($("#wsP").value) || 0;
    closeModal();
    try {
      const r = await runJob("/api/workspace", { samples, payload }, "Mapping workspace…");
      const sm = r.summary;
      openModal("Workspace & payload map", `<div class="kvgrid">` + kv([["Poses solved", `${sm.converged} / ${sm.samples}`], ["Without failure", `${sm.safe}`],
          ["Reach (tip travel)", `${fmt(sm.reach_mm, 1)} mm`], ["x range", `${fmt(sm.x_range[0], 0)} … ${fmt(sm.x_range[1], 0)} mm`],
          ["y range", `${fmt(sm.y_range[0], 0)} … ${fmt(sm.y_range[1], 0)} mm`], ["z range", `${fmt(sm.z_range[0], 0)} … ${fmt(sm.z_range[1], 0)} mm`],
          ...(sm.stiffness_median !== undefined ? [[`Tip stiffness, ${fmt(sm.payload_g, 0)} g`, `${fmt(sm.stiffness_min, 3)} – ${fmt(sm.stiffness_max, 3)} N/mm (median ${fmt(sm.stiffness_median, 3)})`, "txt"],
              ["Safe with payload", `${sm.safe_with_payload}`]] : [])]) + `</div>` +
        (r.image ? `<img src="/${r.image}" style="width:100%;margin-top:8px;border-radius:6px">` : "") +
        `<p class="muted">Data: <a href="/${r.json}" target="_blank">${esc(r.json)}</a></p>`);
    } catch (e) { toast(e.message); }
  };
}
function showDesign() {
  if (!S.model) return toast("Open a model first.");
  const mode = S.model.design_search;
  if (!mode) return toast("Inverse design works on parametric TDCR designs (geometry) and opened parts (print settings).", true);
  const unit = S.model.load_unit;
  const geo = mode === "geometry";
  openModal("Inverse design", `<p class="muted">${geo ? "Searches the geometry (notch depth / pitch / width, disk pitch, backbone size, tendon offset) within ±40 % of the current design." : "Searches the print settings (infill pattern × infill % × wall loops) with the virtual slicer."}
    Every candidate is simulated with the full model, including failure checks, contact and fatigue.</p>
    <div class="tdform" style="grid-template-columns:auto 1fr auto 1fr">
      <label>Target angle [°]</label><input type="number" id="dTa" value="90">
      <label>Max ${unit === "N" ? "force [N]" : "pressure [kPa]"}</label><input type="number" id="dMf" value="${S.model.default_max}" step="any">
      <label>Safety factor</label><input type="number" id="dSf" value="1.5" step="0.1">
      <label>Min stiffness [N/mm]</label><input type="number" id="dMs" step="any" placeholder="optional">
      <label>Min fatigue cycles</label><input type="number" id="dMc" step="any" placeholder="optional, e.g. 1e5">
      <label>Optimise for</label><select id="dObj"><option value="stiffness">stiffest</option><option value="force">least force</option><option value="mass">lightest</option><option value="safety">largest safety margin</option></select>
      ${geo ? `<label>Simulations</label><input type="number" id="dBud" value="45" min="8" max="300">` :
        `<label>Infill %</label><input type="text" id="dInf" value="10,20,35,60"><label>Walls</label><input type="text" id="dWal" value="1,2,3">
         <label>Patterns</label><input type="text" id="dPat" value="grid,gyroid,honeycomb">`}
    </div>
    <div class="row-btns" style="margin:8px 0"><button class="btn primary" id="dRun">Find design</button></div>`);
  $("#dRun").onclick = async () => {
    const num = id => { const v = $(id) ? $(id).value.trim() : ""; return v === "" ? null : parseFloat(v); };
    const body = { target_angle: num("#dTa"), max_force: num("#dMf"), safety_factor: num("#dSf"), min_stiffness: num("#dMs"),
                   min_cycles: num("#dMc"), objective: $("#dObj").value };
    if (geo) body.budget = parseInt($("#dBud").value) || 45;
    else { body.infill = $("#dInf").value.split(",").map(Number).filter(x => x > 0); body.walls = $("#dWal").value.split(",").map(Number).filter(x => x > 0);
           body.patterns = $("#dPat").value.split(",").map(x => x.trim()).filter(Boolean); }
    closeModal();
    try {
      const r = await runJob("/api/design", body, "Searching designs…");
      const top = r.candidates.slice(0, 12);
      const head = geo ? (r.variables || []).map(v => v.path.split(".").join(" ")) : ["settings"];
      openModal("Inverse design – result", `<pre class="desc">${esc(r.summary.join("\n"))}</pre>` +
        (r.file ? `<div class="row-btns" style="margin:6px 0"><button class="btn primary" id="dOpen">Open optimised design (${esc(r.file.split("/").pop())})</button></div>` : "") +
        `<div class="tablebox" style="max-height:300px"><table class="dtable"><thead><tr><th></th>${head.map(h => `<th>${esc(h)}</th>`).join("")}<th>load for target</th><th>util</th><th>fatigue</th><th>k₀ [N/mm]</th><th>mass [g]</th><th>short of</th></tr></thead><tbody>` +
        top.map(c => `<tr><td>${c.feasible ? '<span class="ok">✓</span>' : "–"}</td>${geo ? (r.variables || []).map(v => `<td>${fmt(c.params[v.path], 2)}</td>`).join("") : `<td>${esc(c.label)}</td>`}
          <td>${c.load_for_target !== null && c.load_for_target !== undefined ? fmt(c.load_for_target, 3) : "–"}</td><td>${c.util_at_target !== undefined && c.util_at_target !== null ? fmt(c.util_at_target, 2) : "–"}</td>
          <td>${c.cycles_at_target !== undefined && c.cycles_at_target !== null ? fmtCycles(c.cycles_at_target) : "–"}</td><td>${c.k0 ? fmt(c.k0, 4) : "–"}</td><td>${c.mass_g ? fmt(c.mass_g, 1) : "–"}</td>
          <td class="muted" style="font-size:11px">${esc((c.reasons || []).join("; "))}</td></tr>`).join("") + `</tbody></table></div>`);
      if ($("#dOpen")) $("#dOpen").onclick = async () => { closeModal(); await loadFiles(); loadModel(r.file); };
    } catch (e) { toast(e.message); }
  };
}
function openModal(title, html) {
  $("#modal .modal").classList.remove("wide");
  $("#modalTitle").textContent = title; $("#modalBody").innerHTML = html; $("#modal").classList.add("on");
  $$("[data-act-link]", $("#modalBody")).forEach(a => a.onclick = e => { e.preventDefault(); doAction(a.dataset.actLink); });
}
function closeModal() { $("#modal").classList.remove("on"); }
function wireWelcome(root) {
  $$("[data-quick]", root).forEach(b => b.onclick = () => {
    if (S.files && S.files.length && !S.files.some(f => f.path === b.dataset.quick))
      return toast("This example is not included in this installation - get it from the GitHub repository (examples/files).", true);
    closeModal(); loadModel(b.dataset.quick);
  });
  $$("[data-act-link]", root).forEach(a => a.onclick = e => { e.preventDefault(); doAction(a.dataset.actLink); });
}
async function showValidation() {
  openModal("Validation & accuracy", `<div class="muted">Loading…</div>`);
  try {
    const v = await api("/api/validation");
    const badge = s => `<span class="vbadge ${s}">${s === "pass" ? "agrees" : s === "warn" ? "check" : "fails"}</span>`;
    $("#modalBody").innerHTML = `<p class="muted">Every claim below comes from a script in <span class="mono">validation/</span> that you can rerun.
      Full write-up with sources and limitations: <a href="/docs/VALIDATION.md" target="_blank">docs/VALIDATION.md</a>.</p>` +
      (v.checks.length ? "" : `<p>No results yet. Run the scripts in validation/.</p>`) +
      v.checks.map(c => `<div class="vcard"><div class="vhead">${badge(c.status)}<b>${c.id}</b> ${esc(c.title)}</div>
        <div class="vsum">${esc(c.summary)}</div>
        ${c.rows && c.rows.length ? `<details ${c.rows.length <= 4 ? "open" : ""}><summary>${c.rows.length} rows</summary>
          <table class="dtable"><thead><tr>${c.cols.map(h => `<th>${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>${c.rows.map(r => `<tr>${r.map(x => `<td>${esc(String(x))}</td>`).join("")}</tr>`).join("")}</tbody></table></details>` : ""}
        <div class="vfoot"><span class="mono">python ${esc(c.script)}</span>${c.image ? ` · <a href="/${c.image}" target="_blank">figure</a>` : ""}</div></div>`).join("");
  } catch (e) { $("#modalBody").innerHTML = `<p>${esc(e.message)}</p>`; }
}
function selectTab(group, name) {
  const g = $(`[data-tabs="${group}"]`);
  $$(".tab", g).forEach(t => t.classList.toggle("active", t.dataset.tab === name));
  const pages = g.parentElement.querySelectorAll(":scope > .tab-page");
  pages.forEach(p => p.classList.toggle("active", p.dataset.page === name));
  if (name === "plots") { Object.values(P).forEach(c => c.resize()); }
  if (name === "inspector") drawSection();
  if (group === "bottom") {
    const c = $("#center"), h = c.getBoundingClientRect().height;
    if (name === "study") {
      const cur = parseFloat(getComputedStyle(c).getPropertyValue("--bottom-h")) || 260;
      if (cur < 520 && h > 700) { ST.prevH = cur; c.style.setProperty("--bottom-h", Math.min(640, h - 220) + "px"); }
    } else if (ST.prevH) { c.style.setProperty("--bottom-h", ST.prevH + "px"); ST.prevH = null; }
    setTimeout(() => { Object.values(P).forEach(ch => ch.resize()); }, 30);
  }
}
function initChrome() {
  $$("[data-menu]").forEach(m => {
    m.querySelector(":scope > button").onclick = e => {
      e.stopPropagation(); const was = m.classList.contains("open");
      $$("[data-menu]").forEach(x => x.classList.remove("open")); if (!was) m.classList.add("open");
    };
    m.querySelector(":scope > button").onmouseenter = () => { if ($$("[data-menu].open").length && !m.classList.contains("open")) { $$("[data-menu]").forEach(x => x.classList.remove("open")); m.classList.add("open"); } };
  });
  document.addEventListener("click", () => $$("[data-menu]").forEach(x => x.classList.remove("open")));
  $$("[data-act]").forEach(b => b.addEventListener("click", () => doAction(b.dataset.act)));
  $$("[data-toggle]").forEach(b => b.addEventListener("click", () => { const k = b.dataset.toggle; S.toggles[k] = !S.toggles[k]; applyToggles(); }));
  $$("[data-tabs]").forEach(g => $$(".tab", g).forEach(t => t.onclick = () => selectTab(g.dataset.tabs, t.dataset.tab)));
  $("#runBtn").onclick = runSweep;
  $("#playBtn").onclick = () => setPlaying(!S.playing);
  $("#stepBack").onclick = () => { setPlaying(false); setStep(Math.ceil(S.step) - 1); };
  $("#stepFwd").onclick = () => { setPlaying(false); setStep(Math.floor(S.step) + 1); };
  $("#timeline").oninput = e => { setPlaying(false); setStep(parseFloat(e.target.value)); };
  $("#speed").onchange = e => S.speed = parseFloat(e.target.value);
  $("#colorMode").onchange = e => { S.colorMode = e.target.value; updateMeshes(currentFrame()); updateLegend(); };
  $("#refreshFiles").onclick = loadFiles;
  wireWelcome($("#vpEmpty"));
  $("#modalClose").onclick = closeModal;
  $("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
  const dz = $("#dropzone");
  dz.onclick = () => $("#fileInput").click();
  $("#fileInput").onchange = e => { const f = e.target.files[0]; if (f) uploadFile(f); e.target.value = ""; };
  $("#packInput").onchange = e => { const f = e.target.files[0]; if (f) importPack(f); e.target.value = ""; };
  ["dragenter", "dragover"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); if (ev === "drop" || e.target === document.documentElement) dz.classList.remove("over"); }));
  document.addEventListener("drop", e => { const f = e.dataTransfer.files[0]; if (f) uploadFile(f); });
  // splitters
  const drag = (el, onMove) => el.addEventListener("pointerdown", e => {
    e.preventDefault(); el.classList.add("drag"); el.setPointerCapture(e.pointerId);
    const mv = ev => onMove(ev); const up = () => { el.classList.remove("drag"); el.removeEventListener("pointermove", mv); el.removeEventListener("pointerup", up); Object.values(P).forEach(c => c.resize()); drawSection(); };
    el.addEventListener("pointermove", mv); el.addEventListener("pointerup", up);
  });
  const app = $("#app");
  drag($("#lsplit"), e => app.style.setProperty("--left-w", Math.max(160, Math.min(500, e.clientX)) + "px"));
  drag($("#rsplit"), e => app.style.setProperty("--right-w", Math.max(260, Math.min(700, window.innerWidth - e.clientX)) + "px"));
  drag($("#hsplit"), e => { const r = $("#center").getBoundingClientRect(); $("#center").style.setProperty("--bottom-h", Math.max(120, Math.min(r.height - 160, r.bottom - e.clientY)) + "px"); });
  window.addEventListener("keydown", e => {
    if (e.key === "Escape" && $("#modal").classList.contains("on")) { closeModal(); return; }
    if (e.target.matches("input, textarea, select")) return;
    if (e.key === "?") { doAction("keys"); return; }
    if (e.ctrlKey && e.key === "Enter") { runSweep(); e.preventDefault(); return; }
    if (e.ctrlKey && (e.key === "o" || e.key === "O")) { $("#fileInput").click(); e.preventDefault(); return; }
    if (e.key === "F5") { if (S.model) { loadModel(S.model.path); e.preventDefault(); } return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (k === " ") { setPlaying(!S.playing); e.preventDefault(); }
    else if (k === "ArrowRight") { setPlaying(false); setStep(Math.floor(S.step) + 1); }
    else if (k === "ArrowLeft") { setPlaying(false); setStep(Math.ceil(S.step) - 1); }
    else if (k === "Home") doAction("first");
    else if (k === "1") fitCamera("front"); else if (k === "2") fitCamera("side"); else if (k === "3") fitCamera("top");
    else if (k === "r" || k === "R") fitCamera("reset");
    else if (k === "l" || k === "L") doAction("limit");
    else if (k === "Escape") { S.selRegionId = null; select(null); }
  });
}

// ====================================================================== print-settings study
const PAT_COLORS = { grid: "#4aa3ff", rectilinear: "#ffa23a", aligned_rectilinear: "#d4d65a", triangles: "#5fd07a",
                     honeycomb: "#b18cff", gyroid: "#ff7ad9", cubic: "#3fd0d8", concentric: "#e38f8f" };
const ST = { info: null, results: [], sel: null, sort: null, dir: 1, mode: "curves", sel_pat: null, running: false };
const parseList = s => [...new Set(String(s).split(/[,;\s]+/).map(Number).filter(v => isFinite(v) && v >= 0))];

async function refreshStudy() {
  try {
    // keep the user's inputs while the same file is open (e.g. after opening a variant in 3-D)
    const file = S.model ? S.model.path : null;
    if ($("#stInfill") && ST.formFile === file) {
      ST.form = { infill: $("#stInfill").value, walls: $("#stWalls").value, max: $("#stMax").value, steps: $("#stSteps").value,
                  target: $("#stTarget").value, base: $("#stBase").checked };
    } else { ST.form = null; ST.sel_pat = null; ST.sel = null; }
    ST.formFile = file;
    ST.info = await api("/api/study");
    ST.results = ST.info.results || [];
    renderStudyForm(); renderStudyTable(); drawStudyChart();
  } catch (e) { /* ignore */ }
}
function renderStudyForm() {
  const el = $("#studyForm"), I = ST.info;
  if (!I || !I.available) { el.innerHTML = `<div class="empty-note">${esc(I ? I.reason : "Open a part to compare print settings.")}</div>`; return; }
  const d = I.defaults, cur = d.pattern;
  if (!ST.sel_pat) ST.sel_pat = new Set([cur, "gyroid", "rectilinear"].filter(p => I.patterns.some(x => x.id === p)));
  const inf = [...new Set([10, d.infill_pct, 25, 40].map(v => Math.round(v)))].sort((a, b) => a - b).join(", ");
  const walls = [...new Set([1, d.wall_loops, 3].map(v => Math.round(v)))].sort((a, b) => a - b).join(", ");
  const unit = I.unit, tgt = I.type === "tdcr" ? 90 : 45;
  const F = ST.form || {};
  el.innerHTML = `
    <div class="grp">Infill pattern</div>
    <div class="chips">${I.patterns.map(p => `<span class="chip${ST.sel_pat.has(p.id) ? " on" : ""}${p.id === cur && I.source_kind === "gcode" ? " cur" : ""}" data-pat="${p.id}" title="${p.structure === "stacked" ? "walls stacked layer on layer" : p.structure === "alternating" ? "direction alternates every layer" : "3-D pattern, shifts every layer"}">${esc(p.label)}</span>`).join("")}</div>
    <div class="grp">Values to test</div>
    <div class="row2">
      <label for="stInfill">Infill density [%]</label><input type="text" id="stInfill" value="${esc(F.infill ?? inf)}">
      <label for="stWalls">Wall loops</label><input type="text" id="stWalls" value="${esc(F.walls ?? walls)}">
    </div>
    <div class="grp">Loading</div>
    <div class="row2">
      <label for="stMax">Max load [${unit}]</label><input type="number" id="stMax" step="any" value="${F.max ?? I.max_load}">
      <label for="stSteps">Load steps</label><input type="number" id="stSteps" min="4" max="60" value="${F.steps ?? 15}">
      <label for="stTarget">Target angle [°]</label><input type="number" id="stTarget" step="any" value="${F.target ?? tgt}">
      <label for="stBase">Reference</label><label style="color:var(--text)"><input type="checkbox" id="stBase"${F.base === false ? "" : " checked"}> include the file as printed</label>
    </div>
    <div class="est" id="stEst"></div>
    <div class="row-btns" style="display:flex;gap:6px"><button class="btn primary" id="stRun">Run study</button><button class="btn" id="stStop" disabled>Stop</button></div>
    <div class="note">${I.source_kind === "gcode" ? "Each variant is re-sliced virtually from this file's shape (walls, top/bottom shells, infill) — no slicer needed. Checked against real Bambu Studio slices of the example TDCR: bend angles within ~5 %." :
      "This file has no toolpaths, so the reference row is the 100 % solid model; variants are virtually sliced from its shape."}
      Layer height, line widths and shell layers come from the file (${fmt(d.layer_height, 2)} mm, ${fmt(d.outer_wall_width, 2)}/${fmt(d.inner_wall_width, 2)} mm walls, ${d.top_layers}/${d.bottom_layers} shells).</div>`;
  $$(".chip", el).forEach(c => c.onclick = () => { const p = c.dataset.pat; ST.sel_pat.has(p) ? ST.sel_pat.delete(p) : ST.sel_pat.add(p); c.classList.toggle("on"); updateEst(); });
  ["#stInfill", "#stWalls", "#stBase", "#stSteps"].forEach(s => $(s).addEventListener("input", updateEst));
  $("#stRun").onclick = runStudy;
  $("#stStop").onclick = () => api("/api/study/cancel", {}).catch(() => {});
  updateEst();
}
function updateEst() {
  const n = ST.sel_pat.size * parseList($("#stInfill").value).length * parseList($("#stWalls").value).length;
  const per = 1.2 + 0.12 * (parseInt($("#stSteps").value) || 15), tot = n + ($("#stBase").checked ? 2 : 0);
  $("#stEst").innerHTML = n ? `<b>${n}</b> combinations · about <b>${tot * per < 90 ? Math.round(tot * per) + " s" : Math.round(tot * per / 60) + " min"}</b>` : "Pick at least one pattern, density and wall count.";
  $("#stRun").disabled = !n || n > 120 || ST.running;
}
async function runStudy() {
  const body = { patterns: [...ST.sel_pat], infill: parseList($("#stInfill").value).map(v => Math.min(100, v)),
    walls: parseList($("#stWalls").value).map(Math.round), max_load: parseFloat($("#stMax").value) || null,
    steps: parseInt($("#stSteps").value) || 15, target_angle: parseFloat($("#stTarget").value) || null, baseline: $("#stBase").checked };
  ST.running = true; ST.results = []; ST.sel = null; ST.target = body.target_angle;
  $("#stRun").disabled = true; $("#stStop").disabled = false;
  renderStudyTable(); drawStudyChart();
  try {
    const r = await runJob("/api/study/run", body, "Running print-settings study…", st => {
      if (st.partial && st.partial.length !== ST.results.length) { ST.results = st.partial; renderStudyTable(); drawStudyChart(); }
    });
    ST.results = r.results; ST.target = r.target_angle;
    renderStudyTable(); drawStudyChart();
  } catch (e) { toast(e.message); }
  ST.running = false; $("#stStop").disabled = true; updateEst();
}
const STUDY_COLS = [
  ["label", "Variant"], ["limit_angle", "Max angle"], ["gov_label", "Limited by"], ["limit_load", "at load"],
  ["load_for_target", "Load for target"], ["k0", "Tip stiffness"], ["mass_g", "Material"],
];
const SHORT_LIMIT = { rupture: "rupture", layer_separation: "layer separation", tearing: "tearing", interlayer_shear: "interlayer shear",
  debond: "debond", tendon_cutting: "tendon cutting", anchor_pullout: "anchor pull-out", corner_layer_separation: "corner layer sep.",
  wall_rupture: "wall rupture", wall_layer_separation: "wall layer sep.", ballooning: "ballooning", contact: "gaps close", actuator: "none in range" };
function studyVal(r, k) { return k === "label" ? r.label : r[k]; }
function renderStudyTable() {
  const T = $("#studyTable"), R = ST.results, unit = ST.info ? ST.info.unit : "";
  const tgt = ST.target ?? (ST.info && ST.info.type === "tdcr" ? 90 : 45);
  const heads = { load_for_target: `Load for ${fmt(tgt, 0)}°`, limit_load: `Load at limit` };
  T.tHead.innerHTML = `<tr>${STUDY_COLS.map(([k, l]) => `<th data-k="${k}" class="${ST.sort === k ? "sorted" : ""}" data-dir="${ST.dir > 0 ? "▲" : "▼"}">${heads[k] || l}</th>`).join("")}<th></th></tr>`;
  $$("th[data-k]", T).forEach(th => th.onclick = () => { const k = th.dataset.k; ST.dir = ST.sort === k ? -ST.dir : (k === "limit_angle" || k === "k0" ? -1 : 1); ST.sort = k; renderStudyTable(); });
  const refs = R.filter(r => r.kind !== "variant"), vars = R.filter(r => r.kind === "variant");
  if (ST.sort) vars.sort((a, b) => { const x = studyVal(a, ST.sort), y = studyVal(b, ST.sort);
    if (x === null || x === undefined) return 1; if (y === null || y === undefined) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * ST.dir; });
  const ok = vars.filter(r => r.ok);
  const amax = Math.max(1, ...R.filter(r => r.ok).map(r => r.limit_angle));
  const best = { limit_angle: Math.max(...ok.map(r => r.limit_angle)), load_for_target: Math.min(...ok.filter(r => r.load_for_target !== null).map(r => r.load_for_target)),
                 mass_g: Math.min(...ok.map(r => r.mass_g)), k0: Math.max(...ok.map(r => r.k0 ?? -1)) };
  const isBest = (r, k) => ok.length > 1 && r.kind === "variant" && r[k] !== null && r[k] !== undefined && Math.abs(r[k] - best[k]) < 1e-9;
  T.tBodies[0].innerHTML = [...refs, ...vars].map(r => {
    if (!r.ok) return `<tr data-id="${r.id}" class="${r.kind !== "variant" ? "ref" : ""}"><td>${esc(r.label)}</td><td colspan="6" style="color:var(--bad)">${esc(r.message || "failed")}</td><td></td></tr>`;
    const fail = r.gov_kind === "failure";
    return `<tr data-id="${r.id}" class="${r.kind !== "variant" ? "ref" : ""}${ST.sel === r.id ? " sel" : ""}">
      <td><span class="pdot" style="background:${r.kind === "variant" ? PAT_COLORS[r.pattern] || "#aaa" : "#e8e8e8"}"></span>${esc(r.label)}</td>
      <td class="cbar"><i style="width:${(100 * r.limit_angle / amax).toFixed(0)}%"></i><span class="${isBest(r, "limit_angle") ? "best" : ""}">${fmt(r.limit_angle, 1)}°</span></td>
      <td class="gl${fail ? " fail" : ""}" title="${esc(r.gov_label + (r.gov_where ? " — " + r.gov_where : ""))}">${esc(SHORT_LIMIT[r.governing] || r.gov_label.split(" (")[0])}</td>
      <td>${fmt(r.limit_load, unit === "kPa" ? 0 : 1)} ${unit}</td>
      <td class="${isBest(r, "load_for_target") ? "best" : ""}">${r.load_for_target !== null ? fmt(r.load_for_target, unit === "kPa" ? 0 : 2) + " " + unit : "not reached"}</td>
      <td class="${isBest(r, "k0") ? "best" : ""}">${r.k0 !== null ? fmt(r.k0 * 1000, 1) + " mN/mm" : "–"}</td>
      <td class="${isBest(r, "mass_g") ? "best" : ""}">${fmt(r.mass_g, 2)} g</td>
      <td><button class="btn small open3d" data-open="${r.id}" title="Open this variant in the 3-D view">3-D</button></td></tr>`;
  }).join("") || `<tr><td colspan="8" class="muted" style="padding:10px">${ST.running ? "Running…" : "Pick patterns, densities and wall counts, then Run study."}</td></tr>`;
  $("#studyCount").textContent = R.length ? `${vars.length} variant${vars.length === 1 ? "" : "s"}${refs.length ? " + reference" : ""}${ST.running ? " (running…)" : ""}` : "No study yet";
  $$("tbody tr[data-id]", T).forEach(tr => {
    tr.onclick = () => { ST.sel = +tr.dataset.id; renderStudyTable(); drawStudyChart(); };
    tr.ondblclick = () => openVariant(+tr.dataset.id);
  });
  $$("[data-open]", T).forEach(b => b.onclick = e => { e.stopPropagation(); openVariant(+b.dataset.open); });
  const s = R.find(r => r.id === ST.sel);
  $("#slicerHint").innerHTML = s && s.kind === "variant" ? `To print this in Bambu Studio / OrcaSlicer: <b>Wall loops ${s.wall_loops}</b> · <b>Sparse infill density ${fmt(s.infill_pct, 0)}%</b> · <b>Sparse infill pattern ${esc(s.pattern_label)}</b>` +
    (s.eta < 0.999 ? ` <span class="muted">(infill axial efficiency ${fmt(s.eta, 2)})</span>` : "") : "";
}
async function openVariant(id) {
  const r = ST.results.find(x => x.id === id);
  if (!r) return;
  try {
    setPlaying(false);
    const out = await runJob("/api/study/load", { kind: r.kind, pattern: r.kind === "sliced" ? null : r.pattern, infill_pct: r.infill_pct,
      wall_loops: r.wall_loops, max_load: parseFloat($("#stMax") ? $("#stMax").value : "") || null, steps: parseInt($("#nSteps").value) || null }, `Opening ${r.label}…`);
    const keep = { results: ST.results, sel: id, target: ST.target, sel_pat: ST.sel_pat };
    applyModel(out.model);
    applySweep(out.sweep); setStep(0); setPlaying(true);
    Object.assign(ST, keep); renderStudyTable(); drawStudyChart();
  } catch (e) { toast(e.message); }
}
function initStudyChart() {
  P.study = new Chart($("#chStudy"), { type: "line", data: { datasets: [] }, options: {
    animation: false, responsive: true, maintainAspectRatio: false, parsing: false,
    scales: { x: { type: "linear", title: { display: true, text: "load" }, grid: { color: "#353535" } },
              y: { title: { display: true, text: "tip angle [°]" }, grid: { color: "#353535" } } },
    plugins: { legend: { display: false }, vlines: { lines: [], hlines: [] },
               tooltip: { backgroundColor: "rgba(20,20,20,.95)", borderColor: "#555", borderWidth: 1,
                          callbacks: { label: c => c.dataset.label + (ST.mode === "trade" ? "" : `: ${fmt(c.parsed.y, 1)}°`) } } },
    elements: { point: { radius: 0, hoverRadius: 3 }, line: { borderWidth: 1.4 } },
    onClick: (e, els) => { if (els.length) { const id = P.study.data.datasets[els[0].datasetIndex].rid; if (id !== undefined) { ST.sel = id; renderStudyTable(); drawStudyChart(); } } },
  } });
  $$("#studyChartMode button").forEach(b => b.onclick = () => { ST.mode = b.dataset.m; $$("#studyChartMode button").forEach(x => x.classList.toggle("on", x === b)); drawStudyChart(); });
}
function drawStudyChart() {
  const ch = P.study; if (!ch) return;
  const R = ST.results.filter(r => r.ok), unit = ST.info ? ST.info.unit : "";
  const tgt = ST.target ?? 90;
  const col = r => r.kind === "variant" ? PAT_COLORS[r.pattern] || "#aaa" : "#e8e8e8";
  if (ST.mode === "curves") {
    ch.config.type = "line";
    ch.options.scales.x.title.text = `load [${unit}]`; ch.options.scales.y.title.text = "tip angle [°]";
    ch.data.datasets = R.map(r => {
      const sel = ST.sel === r.id, c = col(r);
      return { label: r.label, rid: r.id, data: r.loads.map((x, i) => ({ x, y: r.angles[i] })), borderColor: sel ? "#f58113" : c + (ST.sel !== null ? "55" : "cc"),
               backgroundColor: c, borderWidth: sel ? 2.6 : 1.3, borderDash: r.kind === "variant" ? [] : [5, 4], order: sel ? 0 : 1,
               pointRadius: 0, pointHoverRadius: 3 };
    });
    ch.options.plugins.vlines.hlines = tgt ? [{ y: tgt, color: "#777", dash: [3, 3] }] : [];
    $("#studyChartNote").textContent = `dashed = reference · line at ${fmt(tgt, 0)}°`;
  } else {
    ch.options.scales.x.title.text = `load for ${fmt(tgt, 0)}° [${unit}]`; ch.options.scales.y.title.text = "max usable angle [°]";
    ch.data.datasets = R.filter(r => r.load_for_target !== null).map(r => ({
      label: `${r.label}: ${fmt(r.load_for_target, 2)} ${unit} for ${fmt(tgt, 0)}°, max ${fmt(r.limit_angle, 0)}°, ${fmt(r.mass_g, 2)} g`, rid: r.id,
      data: [{ x: r.load_for_target, y: r.limit_angle }], showLine: false, pointStyle: r.kind === "variant" ? "circle" : "rectRot",
      pointRadius: (r.wall_loops ? 3 + 1.5 * r.wall_loops : 6) + (ST.sel === r.id ? 2 : 0), pointHoverRadius: 8,
      backgroundColor: ST.sel === r.id ? "#f58113" : col(r) + "bb", borderColor: ST.sel === r.id ? "#fff" : col(r), borderWidth: 1 }));
    ch.options.plugins.vlines.hlines = [];
    $("#studyChartNote").textContent = "← less force · ↑ more bend · size = wall loops";
  }
  ch.update("none");
}

// ====================================================================== boot
async function boot() {
  // one broken part must not stop the rest (file list, inbox polling ...): report it and carry on
  for (const step of [initChrome, initViewport, initCharts, initStudyChart, initTestData, updateLegend]) {
    try { step(); } catch (e) {
      console.error(e);
      fetch("/api/clientlog", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ msg: `${step.name}: ${e && (e.stack || e)}`.slice(0, 500) }) }).catch(() => {});
    }
  }
  logLine("SoftRobot Sim ready. Pick a file in the Resource Browser (Help → Getting started).");
  try { S.types = await api("/api/types"); } catch (e) { /* older server */ }
  await Promise.all([loadFiles(), loadMaterials()]);
  try {
    const info = await api("/api/model");
    if (info && info.path) {
      applyModel(info); renderFiles();
      const sw = await api("/api/sweep");
      if (sw && sw.frames) { applySweep(sw); setStep(sw.governing ? 0 : 0); }
    }
  } catch (e) { /* fresh session */ }
  // slicer hook / watched folder / --open: new files arrive in the server's inbox
  S.inboxSeen = 0;
  try {
    const pg = await api("/api/ping");
    if (pg.platform && pg.platform !== "win32") {        // shortcuts are a Windows feature
      const b = document.querySelector('[data-act="shortcut"]');
      if (b) b.remove();
    }
    if (pg.inbox && pg.inbox.version && pg.inbox.path !== (S.model && S.model.path)) await takeInbox(pg.inbox);
    else S.inboxSeen = pg.inbox ? pg.inbox.version : 0;
  } catch (e) { /* older server */ }
  setInterval(pollInbox, 2000);
  checkUpdate();
}
// installed app: a newer release on GitHub -> a link in the status bar (nothing is downloaded)
async function checkUpdate(tries = 0) {
  try {
    const u = await api("/api/update");
    if (!u.enabled) return;
    if (!u.checked && tries < 10) { setTimeout(() => checkUpdate(tries + 1), 3000); return; }
    if (u.newer) {
      const a = $("#stUpdate");
      a.textContent = `Update available: v${u.latest}`;
      a.title = `You have v${u.current}. Open the download page`;
      a.classList.remove("hidden");
      a.onclick = (e) => { e.preventDefault(); window.open(u.url, "_blank"); };
      logLine(`A newer version (v${u.latest}) is available: ${u.url}`);
    }
  } catch (e) { /* offline or older server */ }
}
async function takeInbox(ib) {
  S.inboxSeen = ib.version;
  logLine(`New file from ${ib.source}: ${ib.path}`);
  toast(`New file from ${ib.source}: ${ib.path.split("/").pop()} – simulating`, true);
  await loadFiles();
  await loadModel(ib.path, true);
}
async function pollInbox() {
  if (S.busy || document.hidden) return;
  try {
    const pg = await api("/api/ping");
    if (pg.inbox && pg.inbox.version > S.inboxSeen) await takeInbox(pg.inbox);
  } catch (e) { /* server stopped */ }
}
// ====================================================================== material packs
function packReportHtml(r) {
  const li = a => a.map(x => `<li>${esc(x)}</li>`).join("");
  let h = "";
  if (r.errors && r.errors.length) h += `<p><b>Not installed</b> - please fix:</p><ul class="packrep">${li(r.errors)}</ul>`;
  if (r.materials && r.materials.length) h += `<p>Materials: ${r.materials.map(esc).join(", ")}</p>`;
  if (r.interfaces && r.interfaces.length) h += `<p>Multi-material bonds: ${r.interfaces.map(esc).join(", ")}</p>`;
  if (r.processes && r.processes.length) h += `<p>Processes: ${r.processes.map(esc).join(", ")}</p>`;
  if (r.warnings && r.warnings.length) h += `<p>Notes:</p><ul class="packrep">${li(r.warnings)}</ul>`;
  return h;
}
async function afterPackChange(msg) {
  await loadMaterials();
  if (S.model) logLine(`${msg} - reload the model (F5) to use the changed materials.`);
}
async function importPack(file) {
  try {
    const r = await (await fetch("/api/packs/import", { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file })).json();
    if (!r.ok && !(r.errors && r.errors.length)) throw new Error(r.error || "import failed");
    if (r.ok) {
      await afterPackChange(`Material pack "${r.name}" ${r.replaced ? "updated" : "installed"}`);
      openModal(`Material pack ${r.replaced ? "updated" : "installed"}: ${r.name}`, packReportHtml(r) +
        `<p class="muted">Use its materials by name in a design or part config (Settings).</p>`);
    } else {
      openModal(`Could not install ${file.name}`, packReportHtml(r));
    }
  } catch (e) { toast(e.message); }
}
function showPacks() {
  const P = S.packs || [];
  const cards = P.length ? P.map((p, i) => `<div class="packcard${p.error ? " bad" : ""}">
      <div class="ph"><b>${esc(p.name)}</b><span class="muted">${p.version ? "v" + esc(p.version) : ""}</span>
        <button class="btn" data-rm="${i}">Remove</button></div>
      ${p.error ? `<div class="pm">Cannot be read: ${esc(p.error)}</div>` : ""}
      ${p.description ? `<div class="pm">${esc(p.description)}</div>` : ""}
      ${p.author ? `<div class="pm">By ${esc(p.author)}</div>` : ""}
      <div class="pm">${[p.materials.length ? `${p.materials.length} material${p.materials.length > 1 ? "s" : ""}: ${p.materials.map(esc).join(", ")}` : "",
        p.interfaces.length ? `bonds: ${p.interfaces.map(esc).join(", ")}` : "",
        p.processes.length ? `processes: ${p.processes.map(esc).join(", ")}` : ""].filter(Boolean).join(" · ")}</div>
      <div class="pm">${esc(p.file)}</div></div>`).join("")
    : `<p class="muted">No material packs installed.</p>`;
  const procs = (S.processes || []).map(p => `<li><b>${esc(p.key)}</b> - ${esc(p.label)}${p.source !== "built-in" ? ` (pack: ${esc(p.source)})` : ""}${p.description ? `: ${esc(p.description)}` : ""}</li>`).join("");
  openModal("Material packs", `<p>A material pack is a file of materials, multi-material bonds and manufacturing
    processes, e.g. one lab's calibrated filaments or the silicones for casting. Packs load after the built-in
    library and before your own calibrations.</p>${cards}
    <p><button class="btn primary" id="pkImport">Import pack…</button> <button class="btn" id="pkExport">Export pack…</button>
    <button class="btn" id="pkExample">Install example: cast silicones</button></p>
    <p>Manufacturing processes (choose one with <code>process = "…"</code> in a design, or Settings → Part → process):</p><ul>${procs}</ul>`);
  $("#pkImport").onclick = () => $("#packInput").click();
  $("#pkExport").onclick = () => showPackExport();
  $("#pkExample").onclick = async () => {
    try {
      const r = await (await fetch("/api/packs/import_path", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: "examples/packs/silicone_casting_example.toml" }) })).json();
      if (!r.ok) return openModal("Could not install the example", r.errors ? packReportHtml(r) : esc(r.error || "failed"));
      await afterPackChange(`Material pack "${r.name}" installed`); showPacks(); toast(`Installed "${r.name}"`, true);
    } catch (e) { toast(e.message); }
  };
  $$("[data-rm]", $("#modalBody")).forEach(b => b.onclick = async () => {
    const p = P[+b.dataset.rm];
    if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Click again to remove"; return; }
    try { await api("/api/packs/remove", { name: p.file }); await afterPackChange(`Material pack "${p.name}" removed`); showPacks(); }
    catch (e) { toast(e.message); }
  });
}
function showPackExport() {
  const mats = [...(S.mats || [])].sort((a, b) => (b.calibrated - a.calibrated) || (!!b.pack - !!a.pack) || a.name.localeCompare(b.name));
  const procs = (S.processes || []).filter(p => p.source !== "built-in");
  openModal("Export material pack", `<p>Writes the chosen materials (in full, so the file does not depend on this
    installation), the bonds between them and any pack processes into one file to share.</p>
    <div class="sform"><label>Pack name <input id="pxName" value="My materials"></label>
    <label>Description <input id="pxDesc" placeholder="printer, nozzle, settings…"></label>
    <label>Author <input id="pxAuth"></label></div>
    <p>Materials (your calibrations are ticked):</p>
    <div class="packlist">${mats.map((m, i) => `<label><input type="checkbox" data-pm="${i}" ${m.calibrated ? "checked" : ""}> ${esc(m.name)}
      <span class="muted">${m.pack ? "pack: " + esc(m.pack) : m.calibrated ? "calibrated" : ""}</span></label>`).join("")}</div>
    ${procs.length ? `<p>Processes:</p><div class="packlist">${procs.map((p, i) => `<label><input type="checkbox" data-pp="${i}"> ${esc(p.label)} (${esc(p.key)})</label>`).join("")}</div>` : ""}
    <p><button class="btn primary" id="pxGo">Export</button></p>`);
  $("#pxGo").onclick = async () => {
    const names = $$("[data-pm]", $("#modalBody")).filter(c => c.checked).map(c => mats[+c.dataset.pm].name);
    const pk = $$("[data-pp]", $("#modalBody")).filter(c => c.checked).map(c => procs[+c.dataset.pp].key);
    try {
      const r = await api("/api/packs/export", { name: $("#pxName").value, description: $("#pxDesc").value,
                                                 author: $("#pxAuth").value, materials: names, processes: pk });
      logLine(`Material pack written: ${r.file}`);
      const a = document.createElement("a"); a.href = "/" + r.path; a.download = r.name; document.body.appendChild(a); a.click(); a.remove();
      closeModal(); toast(`Exported ${names.length} material${names.length === 1 ? "" : "s"} to ${r.name}`, true);
    } catch (e) { toast(e.message); }
  };
}

boot();
