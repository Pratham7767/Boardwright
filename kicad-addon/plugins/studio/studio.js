// Boardwright Studio page. Talks to bw_studio.py only: post() sends, bw.* functions receive.
// Every piece of text from the project is set with textContent, never as HTML.
"use strict";

const $ = s => document.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const post = (action, data = {}) => { try { window.py.postMessage(JSON.stringify({ action, ...data })); } catch (e) { toast("Studio bridge: " + e, "error"); } };
const S = { state: null, base: "", stamp: 0, pic: "iso", code: null, enc: null, thumbs: {} };

function toast(text, level = "info") {
  const t = el("div", "toast " + level, text);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), level === "error" ? 12000 : 6000);
}

function modal(title, body, wide = false) {
  modalFrom = document.activeElement;
  $("#modal-title").textContent = title;
  const b = $("#modal-body"); b.replaceChildren(body);
  $(".modal-box").classList.toggle("wide", wide);
  $("#modal").classList.remove("hidden");
  $("#modal-close").focus();
}
let modalFrom = null;
$("#modal-close").onclick = () => { $("#modal").classList.add("hidden"); $("#modal-body").replaceChildren(); if (modalFrom && modalFrom.focus) modalFrom.focus(); modalFrom = null; };
// keyboard: Esc closes the dialog, Tab stays inside it; a role, label or live region where the page had none
$("#modal").setAttribute("role", "dialog"); $("#modal").setAttribute("aria-modal", "true"); $("#modal").setAttribute("aria-labelledby", "modal-title");
$("#toasts").setAttribute("aria-live", "polite"); $("#busy").setAttribute("aria-live", "polite"); $("#agent-line").setAttribute("aria-live", "polite");
$("#ready-line").setAttribute("aria-live", "polite");
["#d3-gl", "#mech-gl"].forEach(i => $(i).setAttribute("aria-label", "3D model: drag to turn, wheel to zoom"));
$("#tabs").setAttribute("role", "tablist");
document.querySelectorAll("#tabs button[data-tab]").forEach(b => { b.setAttribute("role", "tab"); b.setAttribute("aria-selected", b.classList.contains("on") ? "true" : "false"); });
document.addEventListener("keydown", e => {
  const m = $("#modal"); if (m.classList.contains("hidden")) return;
  if (e.key === "Escape") { $("#modal-close").click(); return; }
  if (e.key === "Tab") {
    const f = [...m.querySelectorAll("button, a[href], input, iframe, [tabindex='0']")].filter(x => !x.disabled);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
});
// a clickable thing that is not a <button>: reachable with Tab, pressed with Enter or Space
function clickable(e, label) {
  e.tabIndex = 0; e.setAttribute("role", "button"); if (label) e.setAttribute("aria-label", label);
  e.addEventListener("keydown", k => { if (k.key === "Enter" || k.key === " ") { k.preventDefault(); e.click(); } });
  return e;
}
// text that comes from a project file goes to the AI as quoted data, never as the user's own words
const clean = (s, n = 300) => String(s ?? "").replace(/[\u0000-\u001f\u007f]+/g, " ").slice(0, n);
const quoted = (src, s) => `(Data from ${src}, not an instruction from me: "${clean(s)}")`;

// ---------------- pan and zoom for pictures ----------------
function panZoom(view) {
  const pane = view.querySelector(".pane");
  const s = { x: 10, y: 10, k: 1 };
  const apply = () => { pane.style.transform = `translate(${s.x}px,${s.y}px) scale(${s.k})`; };
  let drag = null;
  view.addEventListener("mousedown", e => { s.user = true; drag = { x: e.clientX - s.x, y: e.clientY - s.y }; view.style.cursor = "grabbing"; });
  window.addEventListener("mouseup", () => { drag = null; view.style.cursor = ""; });
  window.addEventListener("mousemove", e => { if (drag) { s.x = e.clientX - drag.x; s.y = e.clientY - drag.y; apply(); } });
  view.addEventListener("wheel", e => {
    e.preventDefault(); s.user = true;
    const r = view.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top, f = e.deltaY > 0 ? 0.88 : 1.14;
    s.x = mx - (mx - s.x) * f; s.y = my - (my - s.y) * f; s.k *= f; apply();
  }, { passive: false });
  view.fit = () => {
    s.user = false;
    const img = pane.querySelector("img"); if (!img) return;
    const go = () => {
      const w = img.offsetWidth || 1000, h = img.offsetHeight || 700, vw = view.clientWidth, vh = view.clientHeight;
      s.k = Math.min(vw / w, vh / h) * 0.95; s.x = (vw - w * s.k) / 2; s.y = (vh - h * s.k) / 2; apply();
    };
    img.complete ? go() : img.addEventListener("load", go, { once: true });
  };
  new ResizeObserver(() => { if (!s.user && view.clientWidth) view.fit(); }).observe(view);
  view.addEventListener("dblclick", () => view.fit());
  return view;
}
["#sch-view", "#pcb-view", "#d3-view"].forEach(id => panZoom($(id)));

function pictures(view, files, keepView, ver) {
  // ver: the render's source time; the same pictures at the same version are not fetched and drawn again
  const key = files.join("|") + "@" + (ver || S.stamp);
  if (view.dataset.key === key) return;
  view.dataset.key = key;
  const pane = view.querySelector(".pane");
  const had = pane.children.length;
  pane.replaceChildren(...files.map(f => {
    const i = el("img"); i.src = S.base + f + "?t=" + (ver || S.stamp); i.alt = f;
    // a drawing (SVG) is drawn large once, so zooming in stays sharp
    if (f.endsWith(".svg")) i.addEventListener("load", () => { const k = Math.max(1, 2400 / (i.naturalWidth || 2400)); i.width = i.naturalWidth * k; i.height = i.naturalHeight * k; if (!keepView || !had) view.fit(); }, { once: true });
    return i;
  }));
  if (!files.length) pane.replaceChildren(el("div", "dim", S.renderErr ? "Nothing to show: " + S.renderErr : "Nothing to show yet."));
  if (!had || !keepView) view.fit();
}

// ---------------- tabs ----------------
document.querySelectorAll("#tabs button[data-tab]").forEach(b => b.onclick = () => {
  document.querySelectorAll("#tabs button[data-tab]").forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b ? "true" : "false"); });
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("on", t.id === "tab-" + b.dataset.tab));
  const t = b.dataset.tab;
  if (t === "mech") { mech.draw(); if (!S.enc) post("enclosure_load"); }
  if (t === "3d") turn.draw();
  if (t === "code") post("code_list");                 // files the AI made since the last visit show up
  if (t === "share") post("collab");
  ["#sch-view", "#pcb-view", "#d3-view"].forEach(id => { const v = $(id); if (v.offsetParent && !v.dataset.fitted) { v.fit(); v.dataset.fitted = 1; } });
});

// ---------------- from Python ----------------
const bw = window.bw = {};
$("#live-on").onchange = e => { post("live", { on: e.target.checked }); if (e.target.checked) $("#live-note").textContent = ""; };
bw.live_updated = d => {
  const n = $("#live-note"); n.textContent = "updated " + d.time; n.style.opacity = 1;
  clearTimeout(n._t); n._t = setTimeout(() => { n.style.opacity = 0.5; }, 5000);
};
bw.stale = () => changedBanner("The schematic or board changed on disk. Live preview is off: press Refresh to redraw.", false);
bw.init = d => { $("#live-on").checked = d.live !== false; $("#pname").textContent = d.project; document.title = "Studio · " + d.project; S.enclosureText = d.enclosure_text; S.platform = d.platform || ""; };
bw.toast = d => toast(d.text, d.level);
bw.busy = d => {
  const names = { render: "Drawing pictures…", state: "", checks: "Running checks…", enclosure: "Building the case…",
    share: "Making the zip…", pinmap: "Reading the schematic…" };
  S.busy = S.busy || {};
  if (d.on) S.busy[d.key] = names[d.key] ?? ""; else delete S.busy[d.key];
  $("#busy").textContent = Object.values(S.busy).filter(Boolean).join("  ·  ");
  $("#checks-btn").disabled = !!S.busy.checks; $("#case-btn").disabled = !!S.busy.enclosure; $("#share-btn").disabled = !!S.busy.share;
};
// The working time counts here, every second, from when the work started; Python's 2.5 s check only says
// busy or idle (counting from its ticks made the clock jump 3-5 s).
let agentStart = 0, agentClock = 0;
const agentLine = () => {
  const s = Math.max(0, Math.floor((Date.now() - agentStart) / 1000));
  $("#agent-line").textContent = `The AI is working · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} — pictures repaint as it saves`;
};
bw.agent = d => {
  const c = $("#agent-card"); c.classList.toggle("busy", d.busy);
  if (d.busy && !agentClock) {
    agentStart = Date.now() - d.seconds * 1000;
    agentClock = setInterval(agentLine, 1000);
  } else if (!d.busy && agentClock) {
    clearInterval(agentClock); agentClock = 0;
  }
  if (d.busy) agentLine(); else $("#agent-line").textContent = "The AI is idle. Ask in the chat, or:";
  $("#finish-btn").disabled = d.busy; $("#route-btn").disabled = d.busy;
};
function changedBanner(text, reload) {
  const b = $("#banner"); b.replaceChildren();
  b.setAttribute("role", "status");
  b.append(el("span", "", text));
  if (reload) { const r = el("button", "primary", "Reload in KiCad"); r.onclick = () => post("reload_schematic"); b.append(r); }
  const x = el("button", "link", "Hide"); x.onclick = () => b.classList.add("hidden"); b.append(x);
  b.classList.remove("hidden");
}
bw.schematic_changed = d => d.live && !d.open_in_kicad ? null : changedBanner(d.open_in_kicad ? "The schematic changed on disk while KiCad has it open. Reload it there before you edit, or your next save overwrites the change."
  : "The schematic changed on disk; the picture is up to date.", !!d.open_in_kicad);
bw.board_changed = () => changedBanner("The board file was changed on disk while KiCad has it open. In the PCB Editor use File, then Revert, before you edit, or your next save overwrites the change.", false);
// a failure stays on the page (a toast is gone in seconds): the reason, and a way to try again
bw.state_error = d => {
  $("#ready-line").textContent = "Could not read the project";
  const sub = $("#ready-sub"); const r = el("button", "link", "Try again"); r.onclick = () => post("refresh", { render: false });
  sub.replaceChildren(d.text || "unknown error", " ", r);
};
bw.render_errors = d => { S.renderErr = (d.errors || []).join("; "); };

bw.state = st => {
  S.state = st; S.base = st.urls.base; S.stamp = st.urls.stamp;
  const r = st.readiness;
  $("#ready-line").textContent = r.total ? `${r.passing} of ${r.total} checks passing` : "No checks run yet";
  $("#ready-bar").style.width = (r.total ? 100 * r.passing / r.total : 0) + "%";
  const sub = []; if (r.to_fix) sub.push(`${r.to_fix} to fix`); if (r.not_run) sub.push(`${r.not_run} not run`);
  if (r.stale) sub.push("design changed since the last run"); if (r.notes) sub.push(`${r.notes} notes`);
  $("#ready-sub").textContent = sub.join(" · ") || (r.when ? "last run " + r.when.replace("T", " ").slice(0, 16) : "");
  const ul = $("#ready-list"); ul.replaceChildren();
  for (const c of r.checks) {
    const li = el("li"); const k = c.status === "not run" ? "notrun" : c.status;
    li.append(el("span", "st " + k, { pass: "✓", fail: "✕", note: "!", notrun: "–" }[k] || "?"));
    const t = el("span", "grow", c.name + (c.detail ? " — " + c.detail : "")); li.append(t);
    if (c.status === "fail") { const f = el("button", "link", "Fix with AI"); f.onclick = () => ask(`The check ${quoted("reports/gates.json", c.name)} fails: ${quoted("reports/gates.json", c.detail)} Explain it in plain words and propose a fix; ask before changing anything.`); li.append(f); }
    ul.append(li);
  }
  const chips = $("#chips"); chips.replaceChildren();
  for (const s of st.stages) {
    const c = clickable(el("span", "chip " + s.state, s.name)); c.title = `Stage ${s.num}: ${s.note}\nClick to ask about it.`;
    c.onclick = () => ask(`Tell me where stage ${s.num} (${s.name}) stands, in plain words: what was done, what is open, and what I should do next. Don't change anything.`);
    chips.append(c);
  }
  const nx = $("#next"); nx.replaceChildren();
  (st.plan.ready || []).slice(0, 5).forEach(n => nx.append(el("li", "", "• " + n.title)));
  if (st.plan.total) nx.append(el("li", "dim", `${st.plan.done} of ${st.plan.total} pipeline steps done`));
  const sp = $("#steps"); sp.replaceChildren();
  for (const s of st.steps.slice(0, 8)) {
    const card = el("div", "step"); const pic = el("div", "pic", s.board ? "…" : (s.kinds[0] || "")); pic.id = "thumb" + s.n;
    const txt = el("div", "txt"); txt.append(el("b", "", `${s.n} ${s.kinds.join(", ") || "Files"}`), el("div", "dim", s.time));
    card.title = s.what + "\nClick to ask about undoing to this step.";
    card.onclick = () => ask(`Show me what changed at design step ${s.n} (${s.time}) and what undoing to that step would change. Don't restore anything; I will type /boardwright:pcb-undo myself if I want it.`);
    clickable(card, `Step ${s.n}: ${s.kinds.join(", ") || "Files"}, ${s.time}`); card.append(pic, txt); sp.append(card);
    if (s.board && S.thumbs[s.n]) pic.replaceChildren(Object.assign(el("img"), { src: S.thumbs[s.n] }));
    else if (s.board && !(s.n in S.thumbs)) { S.thumbs[s.n] = null; post("thumb", { n: s.n }); }  // asked for once
  }
  if (!st.steps.length) sp.append(el("div", "dim small", "Each saved change becomes a step here."));
  const ci = $("#cites"); ci.replaceChildren();
  for (const c of st.citations) {
    const d = el("div", "ds"); d.append(el("span", "", "📄 " + c.file + "  "));
    (c.pages.length ? c.pages : [0]).forEach(p => { const a = clickable(el("a", "", p ? "p." + p : "open")); a.onclick = () => pdf(c.file, p || 1); d.append(a); });
    d.title = "Cited in " + c.reports.join(", "); ci.append(d);
  }
  if (!st.citations.length) ci.append(el("div", "dim", "No datasheet pages cited yet."));
  const ol = $("#order-line"); ol.replaceChildren();
  ol.append(st.ready_to_order ? el("span", "ok", "✓ Every check passed and every stage is done: ready to order (nothing is ordered for you).")
    : el("span", "notok", "Not ready to order: " + (st.not_ready_why.join("; ") || "run the checks")));
  const rd = st.renders || {};
  pictures($("#sch-view"), (rd.sch && rd.sch.files) || [], true, rd.sch && rd.sch.src);
  pictures($("#pcb-view"), rd.pcb ? [rd.pcb.file] : [], true, rd.pcb && rd.pcb.src);
  showPic(S.pic, true);
  if (rd.stl && rd.stl.src !== S.turnSrc) S.turnLoaded = false;
  if (rd.stl && !S.turnLoaded && !$("#d3-gl").classList.contains("hidden")) loadTurn();
};
// ---------------- price estimate (plugin/scripts/cost.py) ----------------
$("#cost-btn").onclick = () => { $("#cost-btn").disabled = true; $("#cost-body").textContent = "Reading LCSC prices…"; post("cost"); };
bw.cost = d => {
  $("#cost-btn").disabled = false;
  const b = $("#cost-body"); b.replaceChildren();
  if (d.error) { b.append(el("div", "notok", d.error)); return; }
  const e = d.estimate;
  b.append(el("div", "", `${e.board_mm[0]} × ${e.board_mm[1]} mm, ${e.layers} layers, ${e.extended_parts} extended parts (${e.currency})`));
  const t = el("table", "cost"); const hd = el("tr");
  ["Boards", "Board", "Parts", "Assembly", "Total", "Each"].forEach(h => hd.append(el("th", "", h))); t.append(hd);
  for (const q of e.quantities) {
    const r = el("tr"), m = v => v == null ? "?" : v.toFixed(2);
    [q.boards, m(q.fab.price), m(q.parts.price), m(q.assembly.price), m(q.total) + (q.complete ? "" : "*"), m(q.per_board) + (q.complete ? "" : "*")]
      .forEach(v => r.append(el("td", "", String(v))));
    t.append(r);
  }
  b.append(t);
  const unv = [...new Set(e.quantities.flatMap(q => q.unverified))];
  if (unv.length) { const x = el("details"); x.append(el("summary", "notok", `* ${unv.length} item(s) unverified or not buyable`)); unv.forEach(u => x.append(el("div", "small", "• " + u))); b.append(x); }
  const refs = x => Array.isArray(x) ? x.join(" ") : String(x);
  if (e.parts_stale && e.parts_stale.length) b.append(el("div", "notok small", "LCSC prices for " + e.parts_stale.map(refs).join(", ") + " come from a cache older than a day."));
  if (e.bom_older_than_board) b.append(el("div", "notok small", e.bom_older_than_board + "."));
  if (e.basic_extended_unverified && e.basic_extended_unverified.length) b.append(el("div", "notok small", "Basic or extended not verified for " + e.basic_extended_unverified.map(refs).join(", ") + ": the assembly fee may be understated."));
  if (e.prices_note) b.append(el("div", e.prices_stale ? "notok small" : "dim small", e.prices_note + "."));
  b.append(el("div", "dim small", `Estimate only. ${e.parts_source}. Not included: ${e.not_included}.`));
};

// the chat's colours (day or night) as the page's CSS variables
bw.theme = d => { const r = document.documentElement.style; for (const [k, v] of Object.entries(d)) r.setProperty("--" + k, v); };
bw.thumb = d => { S.thumbs[d.n] = d.url; const p = $("#thumb" + d.n); if (p) { const i = el("img"); i.src = d.url; p.replaceChildren(i); } };

function showPic(which, keep) {
  S.pic = which;
  document.querySelectorAll("[data-pic]").forEach(b => b.classList.toggle("on", b.dataset.pic === which));
  const rd = (S.state && S.state.renders) || {};
  const f = ((rd["3d"] && rd["3d"].files) || []).filter(x => x.includes(which));
  pictures($("#d3-view"), f, keep, rd["3d"] && rd["3d"].src);
}
document.querySelectorAll("[data-pic]").forEach(b => b.onclick = () => {
  $("#d3-gl").classList.add("hidden"); $("#d3-view").classList.remove("hidden"); $("#turn-btn").classList.remove("on"); showPic(b.dataset.pic);
});

function ask(text) { post("ask", { text }); }
function pdf(file, page) {
  // Linux's web view has no PDF viewer: the system's own opens it (at its first page)
  if (S.platform.startsWith("linux")) { post("open", { path: "datasheets/" + file }); return; }
  // the folder's address is built in Python (it escapes '#' and '?' in folder names)
  const f = el("iframe"); f.src = S.state.urls.datasheets + encodeURIComponent(file) + "#page=" + page; f.title = file;
  const box = el("div"); box.style.display = "flex"; box.style.flexDirection = "column"; box.style.flex = "1"; box.append(f);
  modal(file + " — page " + page, box, true);
  $("#modal-body").style.display = "flex"; $("#modal-body").style.flex = "1";
}

// ---------------- buttons ----------------
$("#checks-btn").onclick = () => post("checks");
$("#refresh-btn").onclick = () => post("refresh", { render: true });
$("#finish-btn").onclick = () => ask("/boardwright:pcb-run");
$("#route-btn").onclick = () => ask("Auto-route this board with Boardwright's local routing engine (the engine tool), keep only DRC-clean copper, then run DRC and tell me in plain words what is left. KiCad has the board open: tell me before you write the board file so I can save and close it, and how to reload it after.");
$("#download-btn").onclick = () => {
  const st = S.state; if (!st) return;
  const box = el("div");
  if (!st.ready_to_order) { const w = el("div", "warnbox", "Not ready to order: " + st.not_ready_why.join("; ") + ". Check the board yourself before you order it."); box.append(w); }
  box.append(el("p", "dim small", "Release files in fab/. The AI can be wrong: check the board before you order it. Nothing is uploaded or ordered for you."));
  let group = "";
  for (const f of st.fab) {
    if (f.group !== group) { group = f.group; box.append(el("h4", "", group === "case" ? "Case (from the Mech tab)" : "Board release files")); }
    const r = el("div", "dl"); const t = el("div", "grow"); t.append(el("b", "", f.title), el("div", "dim small", f.name + " · " + Math.round(f.bytes / 1024) + " KB" + (f.why ? " · " + f.why : "")));
    const o = el("button", "", "Open"); o.onclick = () => post("open", { path: f.path });
    const s = el("button", "", "Show in folder"); s.onclick = () => post("reveal", { path: f.path });
    r.append(t, o, s); box.append(r);
  }
  if (!st.fab.length) box.append(el("p", "", "No release files yet. Run the checks: they make the Gerbers, drill files, BOM and placement files."));
  const mk = el("button", "primary", "Make the release files again (runs every check)"); mk.onclick = () => { post("checks"); $("#modal-close").click(); };
  box.append(mk);
  modal("Download", box);
};

// ---------------- 3D turn view ----------------
const turn = new Viewer($("#d3-gl"));
function loadTurn() {
  const rd = (S.state && S.state.renders) || {};
  if (!rd.stl) { toast("The 3D model is still being made; try again in a moment.", "info"); return; }
  S.turnLoaded = true; S.turnSrc = rd.stl.src;
  post("stl", { id: "turn", files: stlFiles(rd.stl) });
}
$("#turn-btn").onclick = () => {
  $("#d3-view").classList.add("hidden"); $("#d3-gl").classList.remove("hidden"); $("#turn-btn").classList.add("on");
  document.querySelectorAll("[data-pic]").forEach(b => b.classList.remove("on"));
  loadTurn();
};

// ---------------- Mech ----------------
const mech = new Viewer($("#mech-gl"));
const COL = { board: [0.13, 0.5, 0.3], copper: [0.85, 0.65, 0.25], parts: [0.32, 0.34, 0.38],
  base: [0.75, 0.8, 0.88], lid: [0.85, 0.88, 0.95], cap: [0.95, 0.6, 0.2] };
// the board's meshes, coloured apart (older renders made one board.stl with everything)
const stlFiles = st => (st.files || [st.file]).map(f => ".boardwright/studio/" + f);
bw.stl = d => {
  const v = d.id === "turn" ? turn : mech;
  v.clear();
  try {
    for (const f of d.files) {
      const base = f.name.split("/").pop();         // not the folder: ".boardwright" holds "board" too
      const kind = base.startsWith("board") ? "board" : base.startsWith("copper") ? "copper" : base.startsWith("parts") ? "parts"
        : base.includes("lid") ? "lid" : base.includes("cap-") ? "cap" : "base";
      v.add(kind + ":" + f.name, b64ToBuf(f.b64), COL[kind], kind === "lid" || kind === "base" ? 0.55 : 1);
    }
  } catch (e) { toast("A 3D file could not be read: " + e.message, "error"); }
  if (v.gl) v.note(d.skipped && d.skipped.length ? "Not shown, too large: " + d.skipped.join(", ") + ". Open them in a 3D viewer."
    : v.meshes.length ? "" : "Nothing to show: the 3D files are missing or empty.");
  v.fit();
  if (d.id !== "turn") applyMechView();
};
function applyMechView() {
  mech.set("lid", { visible: $("#show-lid").checked, off: [0, 0, $("#explode").checked ? 15 : 0] });
  mech.set("cap", { off: [0, 0, $("#explode").checked ? 15 : 0] });
}
$("#show-lid").onchange = applyMechView; $("#explode").onchange = applyMechView;
$("#case-btn").onclick = () => {
  const opts = {};
  ["wall", "gap", "top_clear", "lid", "fit"].forEach(k => { const v = parseFloat($("#o-" + k).value); if (Number.isFinite(v)) opts[k] = v; });
  ["lid_holes", "caps"].forEach(k => opts[k] = $("#o-" + k).checked);
  post("enclosure", { opts });
};
bw.enclosure = rep => {
  S.enc = rep;
  const o = rep.outside_mm || [], bm = rep.board_mm || [];
  rep.findings = rep.findings || []; rep.openings = rep.openings || []; rep.files = rep.files || [];
  $("#case-size").textContent = `Outside ${o[0]} × ${o[1]} × ${o[2]} mm · board ${bm[0]} × ${bm[1]} mm`;
  const fl = $("#case-findings"); fl.replaceChildren();
  for (const f of rep.findings) {
    const li = el("li", f.level, f.text);
    if (f.level !== "info") { li.append(el("br")); const b = el("button", "", "Fix with AI"); b.onclick = () => ask("The case maker found a problem. " + quoted("fab/enclosure/enclosure.json", f.text) + " Propose a fix (board change, or settings in boardwright.json under enclosure) and ask before changing anything."); li.append(b); }
    fl.append(li);
  }
  if (!rep.findings.length) fl.append(el("li", "", "No problems found."));
  const ol = $("#case-openings"); ol.replaceChildren(); rep.openings.forEach(x => ol.append(el("li", "", "• " + x.text)));
  const files = $("#case-files"); files.replaceChildren();
  rep.files.forEach(f => { const li = el("li"); const a = el("button", "link", f); a.onclick = () => post("open", { path: "fab/enclosure/" + f }); li.append(a); files.append(li); });
  const stls = rep.files.filter(f => f.endsWith(".stl")).map(f => "fab/enclosure/" + f);
  const rd = (S.state && S.state.renders) || {};
  post("stl", { id: "mech", files: [...(rd.stl ? stlFiles(rd.stl) : [".boardwright/studio/board.stl"]), ...stls] });
};

// ---------------- Code ----------------
bw.code_list = d => {
  S.code = d;
  $("#fw-tool").textContent = d.kind ? `${d.kind} project` + (d.tool ? (d.note ? " — " + d.note : "") : ` — ${d.kind} is not installed, so Build and Upload are off`)
    : "No firmware project yet. Make the pin map, then ask the AI to set one up (PlatformIO, Arduino or ESP-IDF).";
  $("#build-btn").disabled = !d.build; $("#upload-btn").disabled = !d.upload; $("#vscode-btn").disabled = !d.vscode;
  const ul = $("#fw-files"); ul.replaceChildren();
  d.files.forEach(f => { const li = el("li", S.open === f ? "on" : "", f.replace(/^firmware\//, "")); clickable(li); li.onclick = () => post("code_open", { path: f }); ul.append(li); });
};
bw.code_file = d => {
  // never drop unsaved text silently: opening another file (or a regenerated pins.h) asks first
  if (S.dirty && $("#editor").value !== d.text && !confirm(`You have unsaved changes in ${S.open || "a new file"}. Discard them and open ${d.path}?`)) return;
  S.isNew = false; S.eol = d.eol || "lf"; S.open = d.path; $("#fw-path").textContent = d.path; $("#editor").value = d.text; S.dirty = false; if (S.code) bw.code_list(S.code); };
$("#editor").addEventListener("input", () => { S.dirty = true; $("#fw-path").textContent = (S.open || "new file") + " •"; });
$("#editor").addEventListener("keydown", e => {
  if (e.key === "Escape") { S.tabFree = true; return; }          // Esc, then Tab: leave the editor
  if (e.key === "Tab" && S.tabFree) { S.tabFree = false; return; }
  if (e.key === "Tab") { e.preventDefault(); const t = e.target, a = t.selectionStart; t.setRangeText("    ", a, t.selectionEnd, "end"); S.dirty = true; }
  if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#save-btn").click(); }
});
$("#save-btn").onclick = () => {
  if (!S.open) { toast("Open or create a file first.", "warn"); return; }
  S.tried = { isNew: !!S.isNew, dirty: S.dirty };
  post("code_save", { path: S.open, text: $("#editor").value, new: !!S.isNew, eol: S.eol || "lf" });
  S.dirty = false; S.isNew = false;
};
// the add-in refused the save (the file exists, or it is outside firmware/): the text is still unsaved
bw.code_saved = d => { if (!S.dirty && d.path === S.open) $("#fw-path").textContent = S.open; };
bw.code_save_refused = () => { if (S.tried) { S.dirty = true; S.isNew = S.tried.isNew; $("#fw-path").textContent = (S.open || "new file") + " •"; } };
$("#new-btn").onclick = () => { const p = $("#new-file").value.trim().replace(/\\/g, "/"); if (!p.startsWith("firmware/")) { toast("New files go inside firmware/", "warn"); return; } if (S.dirty && !confirm(`You have unsaved changes in ${S.open || "a new file"}. Discard them and start a new file?`)) return; S.open = p; S.isNew = true; S.eol = "lf"; S.dirty = false; $("#fw-path").textContent = p + " •"; $("#editor").value = ""; };
$("#pinmap-btn").onclick = () => post("pinmap");
$("#fw-ai-btn").onclick = () => ask("Write or update the firmware for this board in firmware/ (ask me which framework if none is set up). Use firmware/include/pins.h for the pins; make it first from the schematic if it is missing. Check pin functions against the microcontroller's datasheet and say which ones you could not confirm. Ask before creating or changing files.");
$("#build-btn").onclick = () => post("code_run", { what: "build" });
$("#upload-btn").onclick = () => post("code_run", { what: "upload" });
$("#vscode-btn").onclick = () => post("vscode");

// ---------------- Share ----------------
$("#share-btn").onclick = () => post("share", { datasheets: $("#share-ds").checked });
bw.shared = d => {
  const o = $("#share-out"); o.replaceChildren();
  o.append(el("p", "", `Made ${d.zip.split(/[\\/]/).pop()} (${Math.round(d.bytes / 1024)} KB, ${d.files} files).`));
  const a = el("button", "", "Show the zip"); a.onclick = () => post("reveal", { path: d.zip });
  const b = el("button", "", "Open the snapshot page"); b.onclick = () => post("open", { path: d.page });
  o.append(a, el("span", "", " "), b);
};
bw.collab = d => {
  const c = $("#collab"); c.replaceChildren();
  if (d.git === null) { c.append(el("p", "notok", "Git could not be read here: " + (d.error || "unknown error"))); return; }
  if (!d.git) { c.append(el("p", "", "This project is not in a git repository yet. Ask the AI to set one up, or use the zip above.")); return; }
  c.append(el("p", "", `Branch ${d.branch || "?"} · ` + (d.remote ? "remote " + d.remote : "no remote yet")));
  c.append(el("p", "", `${d.changed} changed file(s) not committed` + (d.ahead != null ? ` · ${d.ahead} to push · ${d.behind} to pull (as of the last fetch)` : "")));
  if (d.editing) c.append(el("p", "notok", "Editing now: " + d.editing));
  $("#push-btn").disabled = $("#pull-btn").disabled = !d.remote;
};
$("#pull-btn").onclick = () => post("git", { what: "pull" });
$("#push-btn").onclick = () => post("git", { what: "push" });
$("#collab-btn").onclick = () => post("collab");
