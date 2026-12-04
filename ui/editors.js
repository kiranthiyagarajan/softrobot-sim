"use strict";
// Graphical editors that write the same TOML an AI or a text editor would:
//   - tendon editor (Simulation > Tendons…): place tendons on the cross-section, set where each is
//     tied off on the length bar, then fill in its parameters ([[tendon]] tables, tendons.py)
//   - design form (Settings tab for design files): every design key without editing the TOML
//   - new design (File > New design…): start from a template
// Loaded after app.js and uses its helpers ($, $$, esc, fmt, api, toast, openModal, closeModal, loadModel).

const TE = { d: null, list: [], defaults: {}, sel: -1, drag: null };
const SEG_COLS = ["#ffc857", "#4cc9f0", "#f72585", "#90be6d", "#b388ff", "#ff8a65", "#64ffda", "#ffd6a5"];
const TE_OPT = ["max_force", "friction_mu", "pretension", "knot_diameter", "anchor_thickness"];
const TE_LBL = { max_force: ["Max force", "N"], friction_mu: ["Friction μ", ""], pretension: ["Pretension", "N"],
  knot_diameter: ["Knot / crimp diameter", "mm"], anchor_thickness: ["Material under the knot", "mm"] };

async function showTendonEditor() {
  if (!S.model) return toast("Open a model first.", true);
  if (S.model.type !== "tdcr") return toast("Tendons apply to tendon-driven robots (this one is " + S.model.type + ").", true);
  openModal("Tendons", `<div class="muted">Loading…</div>`);
  $("#modal .modal").classList.add("wide");
  try { TE.d = await api("/api/tendons"); } catch (e) { $("#modalBody").innerHTML = `<p>${esc(e.message)}</p>`; return; }
  TE.defaults = { ...TE.d.defaults };
  // keep per-tendon values only where they differ from the defaults (blank = default)
  TE.list = TE.d.tendons.map(t => {
    const o = { name: t.name, hole: t.hole || null, u: t.u, v: t.v, anchor: t.anchor, anchor_tip: !!t.anchor_tip };
    for (const k of TE_OPT) o[k] = (t[k] === undefined || t[k] === null || Math.abs(t[k] - TE.defaults[k]) < 1e-9) ? null : t[k];
    return o;
  });
  TE.sel = -1;
  renderTE();
}

// ---------------------------------------------------------------- helpers
const teAngle = t => ((Math.atan2(t.v, t.u) * 180 / Math.PI) % 360 + 360) % 360;
const teRad = t => Math.hypot(t.u, t.v);
function teSegments() {
  const L = TE.d.length, ends = [];
  const anc = t => t.anchor_tip ? L : Math.min(L, +t.anchor);
  [...TE.list].map(anc).sort((a, b) => a - b).forEach(a => { if (!ends.length || a - ends[ends.length - 1] > 0.5) ends.push(a); });
  const segOf = TE.list.map(t => ends.findIndex(e => Math.abs(e - anc(t)) <= 0.5));
  return { ends, segOf };
}
function teHoleAt(u, v) {
  let best = null;
  for (const h of TE.d.holes) {
    const r = Math.sqrt(h.area / Math.PI), d = Math.hypot(h.u - u, h.v - v);
    if (d <= Math.max(1.0, 1.8 * r) && (!best || d < best.d)) best = { h, d };
  }
  return best ? best.h : null;
}
function teUniqueName(base) {
  const used = new Set(TE.list.map(t => t.name));
  if (base && !used.has(base)) return base;
  for (let i = 1; ; i++) { const n = (base || "T") + (base ? "." + i : i); if (!used.has(n)) return n; }
}
function tePosText(t) {
  return t.hole ? `hole ${t.hole}` : `${fmt(teAngle(t), 0)}° · r ${fmt(teRad(t), 1)}`;
}

// ---------------------------------------------------------------- main view
function renderTE() {
  const d = TE.d, part = d.kind === "part";
  const { ends, segOf } = teSegments();
  const segHtml = ends.length ? ends.map((e, j) => {
    const ids = TE.list.map((t, i) => i).filter(i => segOf[i] === j);
    return `<div class="te-seg"><div class="te-segh"><i style="background:${SEG_COLS[j % SEG_COLS.length]}"></i>Segment ${j + 1}
        <span class="muted">· tied off at ${Math.abs(e - d.length) < 0.5 ? "the tip" : fmt(e, 1) + " mm"} · ${ids.length} tendon${ids.length > 1 ? "s" : ""}</span></div>` +
      ids.map(i => { const t = TE.list[i];
        return `<div class="te-row${i === TE.sel ? " on" : ""}" data-i="${i}"><span class="nm">${esc(t.name)}</span><span class="ps">${esc(tePosText(t))}</span>
          <span class="mf">${fmt(t.max_force ?? TE.defaults.max_force, 1)} N</span>
          <button class="icon-btn" data-edit="${i}" title="Edit">✎</button><button class="icon-btn" data-del="${i}" title="Remove">✕</button></div>`; }).join("") + `</div>`;
  }).join("") : `<div class="empty-note">No tendons yet. Click the cross-section to add one${part ? " (it snaps to a hole)" : ""}.</div>`;
  const autoNote = !d.defined ? `<div class="te-note">${part ? "These are the tendons the app found automatically (planar model)." : "These are the tendons of this design."} Saving turns them into a tendon list${part ? "; the robot is then simulated in 3-D" : ""}.</div>` : "";
  const segNote = d.segments_table ? `<div class="te-note">The design's [[segments]] (equally spaced tendons) are listed one by one and saved as individual tendons.</div>` : "";
  $("#modalBody").innerHTML = `
    <p class="muted" style="margin-bottom:6px">${esc(d.note)} <b>Click</b> the cross-section to add a tendon${part ? " (it snaps to a detected hole and then follows it along the robot)" : ""};
      click a tendon to edit it, drag it to move it. <b>Drag a segment marker</b> on the length bar to change where its tendons are tied off: tendons tied off at the same place form a segment.</p>
    ${autoNote}${segNote}
    <div class="te">
      <div class="te-left">
        <svg id="teSec" class="te-sec"></svg>
        <div class="te-barlbl"><span>base (clamped)</span><span class="sp"></span><span>tip · ${fmt(d.length, 1)} mm</span></div>
        <svg id="teBar" class="te-bar"></svg>
        <div class="te-view muted">Section shown at <b>${fmt(d.s_view, 1)} mm</b> — click the bar to look elsewhere${part ? " (holes that stop early disappear)" : ""}.</div>
      </div>
      <div class="te-right">
        <div class="te-list">${segHtml}</div>
        <div class="te-btns">
          <button class="btn" id="teAdd">Add tendon…</button>
          <button class="btn" id="teSet" title="Several tendons equally spaced around the axis, tied off at the same place">Add a segment (equally spaced)…</button>
          ${part && d.holes.length ? `<button class="btn" id="teHoles" title="A tendon in every detected hole that has none yet">A tendon in every hole</button>` : ""}
        </div>
        <details class="te-def"${d.defined ? "" : " open"}><summary>Defaults for all tendons</summary>
          <div class="sform">${TE_OPT.map(k => `<label>${TE_LBL[k][0]}${TE_LBL[k][1] ? ` [${TE_LBL[k][1]}]` : ""}</label>
            <input type="number" step="any" min="0" id="teDef_${k}" value="${TE.defaults[k]}">`).join("")}</div>
          <div class="muted" style="font-size:11px;margin-top:4px">A tendon uses these unless you set its own value in its dialog.</div>
        </details>
      </div>
    </div>
    <div class="sbtns" style="margin-top:10px">
      <button class="btn primary" id="teSave">Save &amp; re-simulate</button>
      <button class="btn" id="teCancel">Cancel</button>
      ${part && d.defined ? `<button class="btn" id="teAuto" title="Delete the tendon list: back to the planar model with the automatically detected hole">Back to automatic tendon</button>` : ""}
      <span class="sp"></span><span class="muted" style="font-size:11px">Saved as [[tendon]] tables in ${esc((S.model.config_path || "").split("/").pop())}</span>
    </div>
    <div class="te-sub" id="teSub"></div>`;
  drawTESection(); drawTEBar();
  $$(".te-row", $("#modalBody")).forEach(r => r.onclick = e => { if (e.target.closest("button")) return; TE.sel = +r.dataset.i; renderTE(); });
  $$("[data-edit]").forEach(b => b.onclick = () => teDialog(+b.dataset.edit));
  $$("[data-del]").forEach(b => b.onclick = () => { TE.list.splice(+b.dataset.del, 1); TE.sel = -1; renderTE(); });
  $("#teAdd").onclick = () => teNew(TE.d.holes.find(h => !TE.list.some(t => t.hole === h.index)) || null);
  $("#teSet").onclick = teSetDialog;
  if ($("#teHoles")) $("#teHoles").onclick = () => {
    const n0 = TE.list.length;
    for (const h of TE.d.holes) if (!TE.list.some(t => t.hole === h.index))
      TE.list.push({ name: teUniqueName(`H${h.index}`), hole: h.index, u: h.u, v: h.v, anchor: h.s1 >= TE.d.length - 1 ? TE.d.length : h.s1,
        anchor_tip: h.s1 >= TE.d.length - 1, max_force: null, friction_mu: null, pretension: null, knot_diameter: null, anchor_thickness: null });
    toast(`Added ${TE.list.length - n0} tendon(s).`, true); renderTE();
  };
  TE_OPT.forEach(k => $("#teDef_" + k).onchange = e => { const v = parseFloat(e.target.value); if (isFinite(v) && v >= 0) { TE.defaults[k] = v; renderTE(); } });
  $("#teCancel").onclick = closeModal;
  $("#teSave").onclick = () => saveTE(TE.list);
  if ($("#teAuto")) $("#teAuto").onclick = () => saveTE([]);
}

async function saveTE(list) {
  const body = { defaults: TE.defaults, tendons: list.map(t => {
    const o = { name: t.name, anchor_tip: t.anchor_tip, anchor: t.anchor_tip ? "tip" : +t.anchor };
    if (t.hole) o.hole = t.hole; else { o.angle_deg = teAngle(t); o.radius = teRad(t); }
    for (const k of TE_OPT) o[k] = t[k] === null || t[k] === undefined ? null : t[k];
    return o; }) };
  try {
    const r = await api("/api/tendons", body);
    logLine(`Saved ${r.tendons} tendon(s) to ${r.saved}`);
    closeModal();
    await loadModel(S.model.path);
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- cross-section (SVG, mm units, v up)
function drawTESection() {
  const d = TE.d, svg = $("#teSec");
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  const grow = (u, v, r = 0) => { x0 = Math.min(x0, u - r); x1 = Math.max(x1, u + r); y0 = Math.min(y0, v - r); y1 = Math.max(y1, v + r); };
  d.boxes.forEach(b => { grow(b[0], b[2]); grow(b[1], b[3]); });
  d.holes.forEach(h => grow(h.u, h.v, 1));
  TE.list.forEach(t => grow(t.u, t.v, 1));
  if (!isFinite(x0)) { x0 = y0 = -10; x1 = y1 = 10; }
  const span = Math.max(x1 - x0, y1 - y0, 4), pad = 0.14 * span;
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, half = span / 2 + pad;
  TE.view = { x: cx - half, y: -(cy + half), w: 2 * half, h: 2 * half };
  svg.setAttribute("viewBox", `${TE.view.x} ${TE.view.y} ${TE.view.w} ${TE.view.h}`);
  const px = TE.view.w / 420;                                   // one screen pixel in mm (approx.)
  const { segOf } = teSegments();
  let h = `<rect x="${TE.view.x}" y="${TE.view.y}" width="${TE.view.w}" height="${TE.view.h}" fill="#1e1e1e"/>`;
  // grid (5 / 1 mm) and axes
  const step = span > 60 ? 10 : span > 20 ? 5 : 1;
  for (let g = Math.ceil(TE.view.x / step) * step; g < TE.view.x + TE.view.w; g += step)
    h += `<line x1="${g}" y1="${TE.view.y}" x2="${g}" y2="${TE.view.y + TE.view.h}" stroke="#2a2a2a" stroke-width="${px}"/>`;
  for (let g = Math.ceil(TE.view.y / step) * step; g < TE.view.y + TE.view.h; g += step)
    h += `<line x1="${TE.view.x}" y1="${g}" x2="${TE.view.x + TE.view.w}" y2="${g}" stroke="#2a2a2a" stroke-width="${px}"/>`;
  const mats = d.materials;
  d.boxes.forEach(b => {
    if (b[5]) return;
    const mi = (S.model.materials || []).findIndex(m => m.name === mats[b[4]]);
    h += `<rect x="${b[0]}" y="${-b[3]}" width="${b[1] - b[0]}" height="${b[3] - b[2]}" fill="${MAT_COLORS[(mi < 0 ? b[4] : mi) % MAT_COLORS.length]}" opacity=".55"/>`;
  });
  const al = half * 0.45;
  h += `<line x1="0" y1="0" x2="${al}" y2="0" stroke="#e57373" stroke-width="${1.5 * px}"/><line x1="0" y1="0" x2="0" y2="${-al}" stroke="#81c784" stroke-width="${1.5 * px}"/>
    <text x="${al + 3 * px}" y="${4 * px}" fill="#e57373" font-size="${12 * px}">${esc(d.axes[0])}</text>
    <text x="${3 * px}" y="${-al - 3 * px}" fill="#81c784" font-size="${12 * px}">${esc(d.axes[1])}</text>
    <circle cx="0" cy="0" r="${2.5 * px}" fill="#bbb"/>`;
  d.holes.forEach(o => {
    const r = Math.max(Math.sqrt(o.area / Math.PI), 3 * px);
    const used = TE.list.some(t => t.hole === o.index);
    h += `<circle cx="${o.u}" cy="${-o.v}" r="${r}" fill="#111" stroke="${used ? "#777" : "#bbb"}" stroke-dasharray="${2 * px} ${1.5 * px}" stroke-width="${px}"/>
      <text x="${o.u + r + 2 * px}" y="${-o.v - r - 1 * px}" fill="#8a8a8a" font-size="${10 * px}">${o.index}</text>`;
  });
  TE.list.forEach((t, i) => {
    const c = SEG_COLS[(segOf[i] < 0 ? 0 : segOf[i]) % SEG_COLS.length], r = 6 * px;
    h += `<g class="te-t" data-i="${i}"><circle cx="${t.u}" cy="${-t.v}" r="${r}" fill="${c}" stroke="${i === TE.sel ? "#fff" : "#151515"}" stroke-width="${(i === TE.sel ? 2.4 : 1.2) * px}"/>
      <text x="${t.u + r + 2 * px}" y="${-t.v + 4 * px}" fill="${c}" font-size="${11 * px}" font-weight="500">${esc(t.name)}</text></g>`;
  });
  svg.innerHTML = h;
  const toMM = e => { const p = svg.createSVGPoint(); p.x = e.clientX; p.y = e.clientY; const q = p.matrixTransform(svg.getScreenCTM().inverse()); return [q.x, -q.y]; };
  svg.onpointerdown = e => {
    const g = e.target.closest(".te-t");
    const [u, v] = toMM(e);
    TE.drag = { i: g ? +g.dataset.i : -1, u0: u, v0: v, moved: false };
    svg.setPointerCapture(e.pointerId);
  };
  svg.onpointermove = e => {
    const dr = TE.drag; if (!dr || dr.i < 0) return;
    const [u, v] = toMM(e);
    if (!dr.moved && Math.hypot(u - dr.u0, v - dr.v0) < 4 * px) return;
    dr.moved = true;
    const t = TE.list[dr.i], hole = teHoleAt(u, v);
    if (hole) { t.u = hole.u; t.v = hole.v; t.hole = hole.index; } else { t.u = Math.round(u * 10) / 10; t.v = Math.round(v * 10) / 10; t.hole = null; }
    const gi = svg.querySelector(`.te-t[data-i="${dr.i}"]`);
    if (gi) { gi.querySelector("circle").setAttribute("cx", t.u); gi.querySelector("circle").setAttribute("cy", -t.v);
      gi.querySelector("text").setAttribute("x", t.u + 8 * px); gi.querySelector("text").setAttribute("y", -t.v + 4 * px); }
  };
  svg.onpointerup = e => {
    const dr = TE.drag; TE.drag = null; if (!dr) return;
    if (dr.i >= 0) { if (dr.moved) { TE.sel = dr.i; renderTE(); } else { TE.sel = dr.i; teDialog(dr.i); } return; }
    const [u, v] = toMM(e);
    if (Math.hypot(u - dr.u0, v - dr.v0) > 4 * px) return;
    const hole = teHoleAt(u, v);
    teNew(hole, hole ? null : [Math.round(u * 10) / 10, Math.round(v * 10) / 10]);
  };
}

// ---------------------------------------------------------------- length bar with segment markers
function drawTEBar() {
  const d = TE.d, svg = $("#teBar"), L = d.length, W = 1000, H = 54;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("preserveAspectRatio", "none");
  const X = s => 14 + (W - 28) * s / L;
  const { ends } = teSegments();
  let h = `<rect x="0" y="0" width="${W}" height="${H}" fill="#1e1e1e"/><rect x="${X(0) - 10}" y="14" width="10" height="26" fill="#5c5f63"/>
    <rect x="${X(0)}" y="22" width="${X(L) - X(0)}" height="10" rx="3" fill="#3a3a3a"/>`;
  let s0 = 0;
  ends.forEach((e, j) => { h += `<rect x="${X(s0)}" y="22" width="${X(e) - X(s0)}" height="10" fill="${SEG_COLS[j % SEG_COLS.length]}" opacity=".45"/>`; s0 = e; });
  const tick = L > 150 ? 20 : L > 60 ? 10 : 5;
  for (let s = 0; s <= L + 1e-6; s += tick) h += `<line x1="${X(s)}" y1="34" x2="${X(s)}" y2="39" stroke="#777"/><text x="${X(s)}" y="50" fill="#8a8a8a" font-size="10" text-anchor="middle">${s}</text>`;
  d.holes.forEach(o => { if (o.s1 < L - 1) h += `<line x1="${X(o.s1)}" y1="16" x2="${X(o.s1)}" y2="22" stroke="#777"><title>hole ${o.index} ends at ${fmt(o.s1, 1)} mm</title></line>`; });
  h += `<line x1="${X(d.s_view)}" y1="10" x2="${X(d.s_view)}" y2="40" stroke="#fff" stroke-dasharray="3 2" opacity=".6"/>`;
  ends.forEach((e, j) => {
    h += `<g class="te-m" data-j="${j}" style="cursor:ew-resize"><path d="M${X(e)} 21 l-7 -12 h14 z" fill="${SEG_COLS[j % SEG_COLS.length]}" stroke="#151515"/>
      <text x="${X(e)}" y="8" fill="${SEG_COLS[j % SEG_COLS.length]}" font-size="10" text-anchor="middle">${fmt(e, 0)}</text></g>`;
  });
  svg.innerHTML = h;
  const toS = e => { const r = svg.getBoundingClientRect(); return Math.max(0, Math.min(L, ((e.clientX - r.left) / r.width * W - 14) / (W - 28) * L)); };
  // drag state lives in TE: the bar is redrawn (and these handlers re-bound) while dragging
  svg.onpointerdown = e => {
    const m = e.target.closest(".te-m");
    if (m) { const j = +m.dataset.j; TE.barDrag = { j, e0: ends[j], ids: TE.list.map((t, i) => i).filter(i => teSegments().segOf[i] === j) }; svg.setPointerCapture(e.pointerId); }
    else TE.barDrag = { view: true };
  };
  svg.onpointermove = e => {
    const drag = TE.barDrag;
    if (!drag || drag.view) return;
    let s = Math.round(toS(e));
    if (s >= L - 1) s = L;
    s = Math.max(1, s);
    for (const i of drag.ids) { TE.list[i].anchor = s; TE.list[i].anchor_tip = s >= L; }
    drawTEBar(); drawTESection();
  };
  svg.onpointerup = async e => {
    const dr = TE.barDrag; TE.barDrag = null;
    if (!dr) return;
    if (dr.view) {                                      // look at the section somewhere else
      try { const nd = await api("/api/tendons?s=" + toS(e).toFixed(2)); TE.d.boxes = nd.boxes; TE.d.materials = nd.materials; TE.d.s_view = nd.s_view; renderTE(); } catch (er) { toast(er.message); }
      return;
    }
    renderTE();
  };
}

// ---------------------------------------------------------------- parameter dialog (one tendon)
function teNew(hole, at) {
  const L = TE.d.length;
  const t = { name: teUniqueName(""), hole: null, u: 5, v: 0, anchor: L, anchor_tip: true,
    max_force: null, friction_mu: null, pretension: null, knot_diameter: null, anchor_thickness: null };
  if (hole) { t.hole = hole.index; t.u = hole.u; t.v = hole.v; if (hole.s1 < L - 1) { t.anchor = hole.s1; t.anchor_tip = false; } }
  else if (at) { t.u = at[0]; t.v = at[1]; }
  else if (TE.list.length) { const r = Math.max(...TE.list.map(teRad)); t.u = r; t.v = 0; }
  TE.list.push(t);
  teDialog(TE.list.length - 1, true);
}

function teDialog(i, isNew = false) {
  const t = TE.list[i], d = TE.d, L = d.length, part = d.kind === "part";
  TE.sel = i;
  const holeOpts = part ? `<option value="">none (fixed position)</option>` + d.holes.map(h =>
    `<option value="${h.index}"${t.hole === h.index ? " selected" : ""}>hole ${h.index} · ${fmt(h.angle, 0)}° · r ${fmt(h.radius, 1)} mm${h.s1 < L - 1 ? ` · ends at ${fmt(h.s1, 0)} mm` : ""}</option>`).join("") : "";
  const sub = $("#teSub");
  sub.innerHTML = `<div class="te-dlg"><div class="te-dlgh">${isNew ? "New tendon" : "Tendon " + esc(t.name)}</div>
    <div class="sform">
      <label>Name</label><input type="text" id="tdName" value="${esc(t.name)}">
      ${part ? `<label>Follows</label><select id="tdHole">${holeOpts}</select>` : ""}
      <label>Angle [°]</label><input type="number" step="any" id="tdAng" value="${fmt(teAngle(t), 2)}">
      <label>Distance from centre [mm]</label><input type="number" step="any" min="0" id="tdRad" value="${fmt(teRad(t), 3)}">
      <label>Tied off at</label><div class="te-anc"><label class="chk"><input type="checkbox" id="tdTip"${t.anchor_tip ? " checked" : ""}> the tip</label>
        <input type="number" step="any" min="0" max="${L}" id="tdAnc" value="${fmt(t.anchor_tip ? L : t.anchor, 1)}" style="width:80px"> mm from the base</div>
      <label></label><input type="range" id="tdAncR" min="1" max="${L}" step="0.5" value="${t.anchor_tip ? L : t.anchor}">
      <label>${TE_LBL.max_force[0]} [N]</label><input type="number" step="any" min="0" id="td_max_force" value="${t.max_force ?? ""}" placeholder="${TE.defaults.max_force} (default)">
    </div>
    <details class="te-more"${TE_OPT.slice(1).some(k => t[k] !== null && t[k] !== undefined) ? " open" : ""}><summary>More parameters (blank = default)</summary>
      <div class="sform">${TE_OPT.slice(1).map(k => `<label>${TE_LBL[k][0]}${TE_LBL[k][1] ? ` [${TE_LBL[k][1]}]` : ""}</label>
        <input type="number" step="any" min="0" id="td_${k}" value="${t[k] ?? ""}" placeholder="${TE.defaults[k]} (default)">`).join("")}</div>
      <div class="muted" style="font-size:11px;margin-top:4px">Friction acts along the tendon's path (capstan). Pretension is always applied, which
        stiffens the robot (antagonistic co-contraction). Knot diameter and the material under it set the anchor pull-through check.</div>
    </details>
    <div class="sbtns"><button class="btn primary" id="tdOk">${isNew ? "Add" : "OK"}</button><button class="btn" id="tdCancel">Cancel</button>
      ${isNew ? "" : `<span class="sp"></span><button class="btn" id="tdDel">Remove tendon</button>`}</div></div>`;
  sub.classList.add("on");
  const hs = $("#tdHole"), ang = $("#tdAng"), rad = $("#tdRad"), tip = $("#tdTip"), anc = $("#tdAnc"), ancR = $("#tdAncR");
  const syncPos = () => { const fixed = !hs || !hs.value; ang.disabled = rad.disabled = !fixed;
    if (!fixed) { const h = d.holes.find(x => x.index === +hs.value); ang.value = fmt(h.angle, 2); rad.value = fmt(h.radius, 3); } };
  const syncAnc = () => { anc.disabled = ancR.disabled = tip.checked; if (tip.checked) { anc.value = fmt(L, 1); ancR.value = L; } };
  if (hs) hs.onchange = () => { syncPos(); const h = d.holes.find(x => x.index === +hs.value); if (h && h.s1 < L - 1) { tip.checked = false; anc.value = fmt(h.s1, 1); ancR.value = h.s1; syncAnc(); } };
  tip.onchange = syncAnc;
  ancR.oninput = () => { anc.value = ancR.value; if (+ancR.value >= L - 0.5) { tip.checked = true; syncAnc(); } };
  anc.oninput = () => { ancR.value = anc.value; };
  syncPos(); syncAnc();
  const close = () => { sub.classList.remove("on"); sub.innerHTML = ""; };
  $("#tdCancel").onclick = () => { if (isNew) TE.list.splice(i, 1); close(); TE.sel = -1; renderTE(); };
  if ($("#tdDel")) $("#tdDel").onclick = () => { TE.list.splice(i, 1); close(); TE.sel = -1; renderTE(); };
  $("#tdOk").onclick = () => {
    const name = $("#tdName").value.trim() || teUniqueName("");
    if (TE.list.some((x, j) => j !== i && x.name === name)) return toast(`Another tendon is called '${name}'.`, true);
    const out = { ...t, name };
    if (hs && hs.value) { const h = d.holes.find(x => x.index === +hs.value); out.hole = h.index; out.u = h.u; out.v = h.v; }
    else { const a = parseFloat(ang.value), r = parseFloat(rad.value);
      if (!isFinite(a) || !isFinite(r) || r < 0) return toast("Give the angle and the distance from the centre.", true);
      out.hole = null; out.u = r * Math.cos(a * Math.PI / 180); out.v = r * Math.sin(a * Math.PI / 180); }
    if (tip.checked) { out.anchor = L; out.anchor_tip = true; }
    else { const s = parseFloat(anc.value); if (!(s > 0 && s <= L)) return toast(`The anchor must be between 0 and ${fmt(L, 1)} mm.`, true);
      out.anchor = s; out.anchor_tip = s >= L - 0.5; if (out.anchor_tip) out.anchor = L; }
    for (const k of TE_OPT) { const el = $("#td_" + k), v = el.value.trim();
      if (v === "") out[k] = null; else { const x = parseFloat(v); if (!isFinite(x) || x < 0) return toast(`${TE_LBL[k][0]}: give a number ≥ 0 or leave it blank.`, true); out[k] = x; } }
    TE.list[i] = out; close(); renderTE();
  };
  $("#tdName").focus(); $("#tdName").select();
}

// ---------------------------------------------------------------- equally spaced set (one segment)
function teSetDialog() {
  const d = TE.d, L = d.length, part = d.kind === "part";
  const r0 = TE.list.length ? Math.max(...TE.list.map(teRad)) : (d.holes.length ? d.holes[0].radius : 5);
  const sub = $("#teSub");
  sub.innerHTML = `<div class="te-dlg"><div class="te-dlgh">Add a segment of equally spaced tendons</div>
    <div class="sform">
      <label>Number of tendons</label><input type="number" id="tsN" min="1" max="12" value="3">
      <label>Distance from centre [mm]</label><input type="number" step="any" id="tsR" value="${fmt(r0, 2)}">
      <label>First tendon at [°]</label><input type="number" step="any" id="tsP" value="0">
      <label>Tied off at [mm]</label><input type="number" step="any" id="tsA" value="${fmt(L, 1)}">
      <label>Max force [N]</label><input type="number" step="any" id="tsF" placeholder="${TE.defaults.max_force} (default)">
      <label>Names</label><input type="text" id="tsName" value="S${teSegments().ends.length + 1}">
      ${part && d.holes.length ? `<label></label><label class="chk"><input type="checkbox" id="tsSnap" checked> put each tendon in the nearest hole</label>` : ""}
    </div>
    <div class="muted" style="font-size:11px;margin-top:4px">Three or more tendons let the segment bend in any direction; two opposite tendons bend it in one plane.</div>
    <div class="sbtns"><button class="btn primary" id="tsOk">Add</button><button class="btn" id="tsCancel">Cancel</button></div></div>`;
  sub.classList.add("on");
  const close = () => { sub.classList.remove("on"); sub.innerHTML = ""; };
  $("#tsCancel").onclick = close;
  $("#tsOk").onclick = () => {
    const n = parseInt($("#tsN").value), r = parseFloat($("#tsR").value), ph = parseFloat($("#tsP").value) || 0, a = parseFloat($("#tsA").value);
    const F = $("#tsF").value.trim() === "" ? null : parseFloat($("#tsF").value), base = $("#tsName").value.trim() || "S";
    if (!(n >= 1 && n <= 12) || !(r > 0) || !(a > 0 && a <= L + 1e-6)) return toast("Check the number of tendons, distance and anchor.", true);
    const snap = $("#tsSnap") && $("#tsSnap").checked;
    for (let k = 0; k < n; k++) {
      const ang = (ph + 360 * k / n) * Math.PI / 180;
      let u = r * Math.cos(ang), v = r * Math.sin(ang), hole = null;
      if (snap) {
        const free = d.holes.filter(h => !TE.list.some(t => t.hole === h.index));
        const best = free.map(h => ({ h, dd: Math.hypot(h.u - u, h.v - v) })).sort((x, y) => x.dd - y.dd)[0];
        if (best && best.dd < Math.max(2, 0.35 * r)) { hole = best.h.index; u = best.h.u; v = best.h.v; }
      }
      TE.list.push({ name: teUniqueName(`${base}.${k + 1}`), hole, u, v, anchor: a >= L - 0.5 ? L : a, anchor_tip: a >= L - 0.5,
        max_force: F, friction_mu: null, pretension: null, knot_diameter: null, anchor_thickness: null });
    }
    close(); renderTE();
  };
}

// ====================================================================== design form (Settings tab)
const DOPT = {
  layout: ["uniform", "notched", "disks"], shape: ["rect", "circle", "tube", "rect_tube"], side: ["both", "tendon", "opposite", "alternating"],
  join: ["stacked", "sleeve"], orientation: ["vertical", "flat_y", "flat_z"],
};
// [section, title, fields, show(design)]; field = [key, kind, unit|options, placeholder]
const DSPEC = [
  ["", "Design", [["name", "text"], ["process", "process"]], () => true],
  ["geometry", "Geometry", [["length", "num", "mm", 100], ["layout", "select", DOPT.layout], ["base_angle_deg", "num", "°", 90]], d => d.type !== "pneumatic"],
  ["backbone", "Backbone", [["shape", "select", DOPT.shape], ["height", "num", "mm", 8], ["width", "num", "mm", 8], ["diameter", "num", "mm", 8],
    ["inner_diameter", "num", "mm", 2], ["wall", "num", "mm", 1.2], ["material", "mat"]], d => d.type !== "pneumatic"],
  ["notches", "Notches", [["pitch", "num", "mm", 6], ["width", "num", "mm", 2], ["depth", "num", "mm", 2.5], ["side", "select", DOPT.side],
    ["root_radius", "num", "mm", 1]], d => d.type !== "pneumatic" && (d.geometry || {}).layout === "notched"],
  ["disks", "Disks", [["pitch", "num", "mm", 10], ["thickness", "num", "mm", 2], ["diameter", "num", "mm", 18], ["material", "mat"],
    ["join", "select", DOPT.join], ["fillet_radius", "num", "mm", 0.4]], d => d.type !== "pneumatic" && (d.geometry || {}).layout === "disks"],
  ["tendons", "Tendons", [["offset", "num", "mm", 3], ["hole_diameter", "num", "mm", 1.2], ["antagonist", "bool"], ["friction_mu", "num", "", 0.1],
    ["pretension", "num", "N", 0], ["tip_anchor_thickness", "num", "mm", 2], ["knot_diameter", "num", "mm", 2]], d => d.type !== "pneumatic"],
  ["print", "Print", [["orientation", "select", DOPT.orientation], ["layer_height", "num", "mm", 0.2], ["line_width", "num", "mm", 0.42]], d => d.type !== "pneumatic"],
  ["loads", "Loads", [["max_tendon_force", "num", "N", 30], ["steps", "int", "", 25], ["gravity", "bool"], ["payload_g", "num", "g", 0]], d => d.type !== "pneumatic"],
  ["body", "Body", [["material", "mat"], ["n_chambers", "int", "", 6], ["chamber_length", "num", "mm", 6], ["wall_between", "num", "mm", 1.2], ["gap", "num", "mm", 1.5],
    ["cavity_width", "num", "mm", 12], ["cavity_height", "num", "mm", 8], ["wall_top", "num", "mm", 1.2], ["wall_side", "num", "mm", 1.2], ["base", "num", "mm", 2.4],
    ["corner_radius", "num", "mm", 0.6], ["base_cap", "num", "mm", 6], ["tip_cap", "num", "mm", 3], ["channel_width", "num", "mm", 2], ["channel_height", "num", "mm", 1]],
    d => d.type === "pneumatic"],
  ["strain_limit", "Strain-limiting layer", [["material", "mat"], ["thickness", "num", "mm", 0.6]], d => d.type === "pneumatic"],
];
const SHAPE_KEYS = { rect: ["height", "width"], circle: ["diameter"], tube: ["diameter", "inner_diameter"], rect_tube: ["height", "width", "wall"] };

function designFormHtml(m) {
  const d = m.design || {}, perTendon = !!(d.tendon || d.segments);
  let h = `<div class="sform" id="dform">`;
  for (const [sec, title, fields, show] of DSPEC) {
    if (!show(d)) continue;
    const vals = sec ? (d[sec] || {}) : d;
    h += `<div class="sh">${title}${sec === "tendons" ? ` <button class="btn mini" data-act-link="tendons" style="margin-left:8px">Tendon editor…</button>` : ""}</div>`;
    for (const [k, kind, ex, ph] of fields) {
      if (sec === "backbone" && SHAPE_KEYS[vals.shape || "rect"] && ["height", "width", "diameter", "inner_diameter", "wall"].includes(k)
          && !SHAPE_KEYS[vals.shape || "rect"].includes(k)) continue;
      if (sec === "geometry" && k === "length" && d.segments) continue;
      if (sec === "tendons" && perTendon && ["offset", "antagonist"].includes(k)) continue;
      if (sec === "loads" && k === "payload_g" && !perTendon) continue;
      if (sec === "tendons" && k === "pretension" && !perTendon) continue;
      const id = `dz__${sec}__${k}`, v = vals[k], missing = v === undefined;
      // a key the file does not have shows its default; it is written only if changed (or its table is new)
      const dflt = kind === "select" ? ex[0] : kind === "process" ? "fdm" : kind === "mat" ? (sec === "disks" || sec === "strain_limit" ? "PLA" : "TPU_95A")
        : kind === "bool" ? false : kind === "text" ? "" : (ph ?? "");
      const nw = missing ? ` data-new="1" data-ph="${esc(String(dflt))}"` : "";
      const cur = missing ? dflt : v;
      let inp;
      if (kind === "select") inp = `<select id="${id}"${nw}>${ex.map(o => `<option${String(cur) === o ? " selected" : ""}>${o}</option>`).join("")}</select>`;
      else if (kind === "process") inp = `<select id="${id}"${nw}>${(S.processes || [{ key: "fdm" }, { key: "cast" }]).map(p => `<option${String(cur) === p.key ? " selected" : ""}>${esc(p.key)}</option>`).join("")}</select>`;
      else if (kind === "mat") { const opts = (S.mats || []).map(x => x.name); if (cur && !opts.includes(cur)) opts.unshift(cur);
        inp = `<select id="${id}"${nw}>${opts.map(o => `<option${o === cur ? " selected" : ""}>${esc(o)}</option>`).join("")}</select>`; }
      else if (kind === "bool") inp = `<input type="checkbox" id="${id}"${cur ? " checked" : ""}${nw}>`;
      else if (kind === "text") inp = `<input type="text" id="${id}" value="${esc(cur)}"${nw}>`;
      else inp = `<input type="number" step="any" id="${id}" value="${cur}"${nw}>`;
      h += `<label for="${id}" title="${sec ? sec + "." : ""}${k}">${k.replace(/_/g, " ")}${ex && kind !== "select" && typeof ex === "string" ? ` [${ex}]` : ""}</label>${inp}`;
    }
  }
  h += `</div>`;
  if (perTendon) h += `<div class="muted" style="font-size:11px;margin-top:4px">This design has individual tendons: open the <a href="#" data-act-link="tendons">tendon editor</a> to change them.</div>`;
  return h;
}

function designPatch(m) {
  const d = m.design || {}, patch = {};
  $$("[id^=dz__]").forEach(i => {
    const [, sec, k] = i.id.split("__");
    const old = sec ? (d[sec] || {})[k] : d[k];
    let v;
    if (i.type === "checkbox") v = i.checked;
    else if (i.type === "number") { if (i.value === "") return; v = /n_chambers|steps/.test(k) ? parseInt(i.value) : parseFloat(i.value); }
    else v = i.value;
    if (old === v || (typeof old === "number" && typeof v === "number" && Math.abs(old - v) < 1e-12)) return;
    // a default shown for a missing key: write it only when changed, or when its whole table is new
    if (old === undefined && i.dataset.new && (sec === "" || d[sec]) && String(v) === String(i.dataset.ph)) return;
    (patch[sec] = patch[sec] || {})[k] = v;
  });
  return patch;
}

function designCollect(m) {
  // current form values -> m.design (so a re-render keeps what was typed)
  const d = JSON.parse(JSON.stringify(m.design || {}));
  $$("[id^=dz__]").forEach(i => {
    const [, sec, k] = i.id.split("__");
    let v;
    if (i.type === "checkbox") v = i.checked;
    else if (i.type === "number") { if (i.value === "") return; v = /n_chambers|steps/.test(k) ? parseInt(i.value) : parseFloat(i.value); }
    else v = i.value;
    if (i.dataset.new && String(v) === String(i.dataset.ph)) return;      // untouched default
    if (sec) d[sec] = { ...(d[sec] || {}), [k]: v }; else d[k] = v;
  });
  m.design = d;
}

function wireDesignForm(m, onChange) {
  // layout / shape changes show other fields: re-render with everything typed so far kept
  ["dz__geometry__layout", "dz__backbone__shape"].forEach(id => {
    const el = document.getElementById(id); if (!el) return;
    el.onchange = () => { designCollect(m); onChange(); };
  });
  $$("[data-act-link]", $("#settings")).forEach(a => a.onclick = e => { e.preventDefault(); doAction(a.dataset.actLink); });
}

// ====================================================================== new design from a template
async function showNewDesign() {
  let t;
  try { t = await api("/api/templates"); } catch (e) { return toast(e.message); }
  openModal("New design", `<p class="muted">Starts a design file from a template; change everything afterwards in the <b>Settings</b> tab (and the
      tendons in <b>Simulation → Tendons…</b>). No CAD needed: the app builds the geometry from the numbers.</p>
    <div class="te-tpls">${t.templates.map((x, i) => `<label class="te-tpl"><input type="radio" name="tpl" value="${esc(x.file)}"${i ? "" : " checked"}>
      <b>${esc(x.title)}</b><span class="muted">${esc(x.description)}</span></label>`).join("")}</div>
    <div class="sform" style="margin-top:10px"><label>File name</label><input type="text" id="ndName" value="my_robot"></div>
    <div class="sbtns" style="margin-top:10px"><button class="btn primary" id="ndOk">Create &amp; open</button><button class="btn" id="ndCancel">Cancel</button></div>`);
  $("#ndCancel").onclick = closeModal;
  $("#ndOk").onclick = async () => {
    const tpl = ($("input[name=tpl]:checked") || {}).value, name = $("#ndName").value.trim();
    if (!name) return toast("Give the design a file name.", true);
    try {
      const r = await api("/api/new_design", { template: tpl, name });
      closeModal(); await loadFiles(); await loadModel(r.path);
      document.querySelector('[data-tab="settings"]')?.click();
    } catch (e) { toast(e.message); }
  };
}
