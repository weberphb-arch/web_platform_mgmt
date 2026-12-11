"use strict";
/* Virtualisierungs-Toolbox (Web) - vCenter / SCVMM / Hyper-V. Reines JavaScript, keine Abhaengigkeiten, kein innerHTML mit Fremdtext. */
(function () {
const $ = (s, r) => (r || document).querySelector(s);
{ const rc = Element.prototype.replaceChildren; Element.prototype.replaceChildren = function (...a) { return rc.apply(this, a.flat(Infinity).filter(x => x != null && x !== false)); }; }
let I18N = {}, LANG = "de", SESS = null, META = null, TAB = "cap";

// ---------------------------------------------------------------- Helfer
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
function t(key, args) {
  let s = (I18N[key] && (I18N[key][LANG] || I18N[key].en || I18N[key].de)) || key;
  if (args) {
    if (Array.isArray(args)) s = s.replace(/\{(\d+)\}/g, (m, i) => (args[+i] ?? m));
    else s = s.replace(/\{(\w+)\}/g, (m, k) => (args[k] ?? m));
  }
  return s;
}
const has = k => !!I18N[k];
function msg(prefix, code, args) { const k = prefix + code; return has(k) ? t(k, args || {}) : code + (args && Object.keys(args).length ? " " + JSON.stringify(args) : ""); }
const num = (v, d) => (v == null || v === "" ? "" : Number(v).toLocaleString(LANG, { maximumFractionDigits: d == null ? 0 : d }));
function store(k, v) { try { if (v === undefined) return localStorage.getItem("tb_" + k); localStorage.setItem("tb_" + k, v); } catch (e) { return null; } }
function applyT(root) { (root || document).querySelectorAll("[data-t]").forEach(e => { e.textContent = t(e.dataset.t); }); }

class ApiError extends Error { constructor(st, d) { super(d.error || "error"); this.status = st; this.data = d; } }
async function api(method, path, body) {
  const opt = { method, headers: { "X-Requested-With": "toolbox" }, credentials: "same-origin" };
  if (method === "POST") { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body || {}); }
  const r = await fetch(path, opt);
  let d = {}; try { d = await r.json(); } catch (e) { /* kein JSON */ }
  if (r.status === 401 && d.error === "not_logged_in" && SESS) { SESS = null; showLogin(t("w.session.expired")); throw new ApiError(401, d); }
  if (!r.ok) throw new ApiError(r.status, d);
  return d;
}
const GET = p => api("GET", p), POST = (p, b) => api("POST", p, b);
function errText(e) {
  if (!(e instanceof ApiError)) return String(e.message || e);
  const d = e.data || {};
  return msg("w.err.", d.error || "server_error", Object.assign({ message: d.message || "" }, d)) || (d.message || "");
}
function toast(el, text, cls) { el.replaceChildren(h("span", { class: cls || "" }, text)); }
function qs(o) { return Object.entries(o).filter(([, v]) => v !== "" && v != null).map(([k, v]) => encodeURIComponent(k) + "=" + encodeURIComponent(v)).join("&"); }
function typeTag(ty) { return h("span", { class: "tag " + ty }, t("w.type." + ty)); }
const sleep = ms => new Promise(r => setTimeout(r, ms));
function csvDownload(name, head, rows) {
  const esc = v => { v = String(v ?? ""); return /[;"\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
  const txt = "﻿" + [head, ...rows].map(r => r.map(esc).join(";")).join("\r\n");
  const a = h("a", { href: URL.createObjectURL(new Blob([txt], { type: "text/csv" })), download: name }); document.body.append(a); a.click(); a.remove();
}
function sortable(table) {
  table.querySelectorAll("th").forEach((th, i) => th.addEventListener("click", () => {
    const body = table.tBodies[0], rows = [...body.rows], asc = th.dataset.asc !== "1"; th.dataset.asc = asc ? "1" : "0";
    const val = r => { const c = r.cells[i]; return c.dataset.v ?? c.textContent; };
    rows.sort((a, b) => { const x = val(a), y = val(b), nx = parseFloat(x), ny = parseFloat(y); const r = (!isNaN(nx) && !isNaN(ny) && /^-?[\d.]/.test(x) && /^-?[\d.]/.test(y)) ? nx - ny : String(x).localeCompare(String(y), LANG); return asc ? r : -r; });
    rows.forEach(r => body.append(r));
  }));
}
function mkTable(cols, rows, opt) {
  opt = opt || {};
  const tb = h("tbody");
  rows.forEach(r => {
    const tr = h("tr", { class: (opt.rowClass ? opt.rowClass(r) : "") + (opt.onRow ? " click" : "") });
    cols.forEach(c => { const v = c.f(r); const td = h("td", { class: c.n ? "n" : "" }, v); if (c.v) td.dataset.v = c.v(r); tr.append(td); });
    if (opt.onRow) tr.addEventListener("click", () => { tb.querySelectorAll("tr.sel").forEach(x => x.classList.remove("sel")); tr.classList.add("sel"); opt.onRow(r, tr); });
    tb.append(tr);
  });
  const tbl = h("table", {}, h("thead", {}, h("tr", {}, cols.map(c => h("th", { class: c.n ? "n" : "" }, c.h)))), tb);
  sortable(tbl);
  return h("div", { class: "tw" }, tbl);
}
function errList(errs) { return errs && errs.length ? h("p", { class: "err" }, t("w.errors") + ": ", errs.map(e => (e.vcenter || "") + " - " + e.error).join(" | ")) : null; }
function connsOf(types) { return SESS.vcenters.filter(c => c.status === "connected" && (!types || types.includes(c.type))); }
function changeField(id) { return h("label", {}, t("w.change"), h("input", { id: id || "chg", placeholder: "CHG0012345", maxlength: 64, size: 18 })); }
function chg(id) { return ($("#" + (id || "chg")).value || "").trim(); }
function needChange(id) { const c = chg(id); if (!c) { alert(t("w.err.change_required")); return null; } return c; }
function pcMsg(m) { return msg("w.pc.", m.code, Object.assign({}, m.args, m.args && m.args.hint ? { hint: msg("w.size.", m.args.hint, m.args.args || {}) } : {})); }
function sizeText(sh) {
  const parts = [msg("w.size.", sh.code, sh.args)]; if (sh.vram && sh.vram.code) parts.push(msg("w.size.", sh.vram.code, sh.vram.args));
  return parts.join(" - ");
}
function tshirtSelect(onPick) {
  const s = h("select", {}, h("option", { value: "" }, "-"), SESS.tshirts.map(x => h("option", { value: x.vcpu + "/" + x.ram_gb }, `${x.name}  (${x.vcpu} vCPU / ${x.ram_gb} GB)`)));
  s.addEventListener("change", () => { if (s.value) { const [c, r] = s.value.split("/"); onPick(+c, +r); } });
  return s;
}
function sizeInputs(prefix, cpu, ram) {
  const c = h("input", { id: prefix + "cpu", type: "number", min: 1, max: 1024, value: cpu }), r = h("input", { id: prefix + "ram", type: "number", min: 1, max: 65536, value: ram });
  const ts = tshirtSelect((a, b) => { c.value = a; r.value = b; c.dispatchEvent(new Event("input")); });
  return [h("label", {}, t("lbl.vcpu"), c), h("label", {}, t("lbl.ram"), r), h("label", {}, t("lbl.tshirt"), ts)];
}
function capOpts(p, withWl) {
  return [
    h("label", {}, t("lbl.oc"), h("input", { id: p + "oc", type: "number", min: 0.1, max: 5, step: 0.1, value: store("oc") || 1 })),
    h("label", { title: t("w.cap.reservehint") }, t("lbl.reserve"), h("input", { id: p + "reserve", type: "number", min: 0, max: 256, value: store("reserve") ?? SESS.reserve ?? 0 })),
    h("label", { class: "inline" }, h("input", { id: p + "ht", type: "checkbox", checked: store("ht") === "1" }), t("chk.ht.short")),
    h("label", { class: "inline" }, h("input", { id: p + "off", type: "checkbox", checked: store("off") !== "0" }), t("chk.off")),
  ];
}
function capVals(p) {
  const v = { oc: $("#" + p + "oc").value, reserve: $("#" + p + "reserve").value, ht: $("#" + p + "ht").checked, off: $("#" + p + "off").checked };
  store("oc", v.oc); store("reserve", v.reserve); store("ht", v.ht ? "1" : "0"); store("off", v.off ? "1" : "0"); return v;
}

// ---------------------------------------------------------------- Anmeldung / Rahmen
function showLogin(err) {
  $("#app-view").hidden = true; $("#login-view").hidden = false; $("#whoami").textContent = ""; $("#btn-logout").hidden = true; $("#conns").replaceChildren();
  $("#lg-err").textContent = err || ""; $("#lg-pass").value = "";
}
function banners() {
  const b = $("#banner"); b.replaceChildren();
  if (META && META.demo) b.append(h("div", { class: "b demo" }, t("w.demo")));
  if (META && !META.write) b.append(h("div", { class: "b ro" }, t("w.readonly")));
}
function renderConns() {
  $("#conns").replaceChildren(...SESS.vcenters.map(c => h("span", { class: "chip " + (c.status === "connected" ? "" : "failed"), title: c.error || (c.version + " " + (c.build || "")) }, h("i"), c.name, " (", t("w.type." + c.type), ")")));
}
async function enter() {
  SESS = await GET("/api/session");
  $("#login-view").hidden = true; $("#app-view").hidden = false; $("#btn-logout").hidden = false; $("#whoami").textContent = SESS.user;
  renderConns(); renderTabs(); openTab(store("tab") || "");
}
const NEEDS = { aff: ["scvmm"], nb: ["scvmm"], ns: ["scvmm", "hv"], hu: ["scvmm", "hv"] };
function renderTabs() {
  const side = $("#side"); side.replaceChildren();
  const open = new Set((store("open") || "").split("|").filter(Boolean));
  const saveOpen = () => store("open", [...open].join("|"));
  function build(nodes, depth) {
    return h("ul", { class: "tree d" + depth }, nodes.map(n => {
      const kids = n.children || [], isOpen = open.has(n.id);
      const row = h("div", { class: "node" + (n.page ? "" : " ph"), "data-id": n.id, title: n.page ? "" : t("w.ph.title") },
        h("span", { class: "tg" }, kids.length ? (isOpen ? "▾" : "▸") : ""), h("span", { class: "lb" }, n.id));
      const sub = kids.length ? build(kids, depth + 1) : null;
      if (sub) sub.hidden = !isOpen;
      row.addEventListener("click", () => {
        if (kids.length) { if (open.has(n.id)) open.delete(n.id); else open.add(n.id); saveOpen(); }
        renderTabs(); if (n.page || !kids.length) openNode(n); else { TAB = TAB; renderTabs(); }
      });
      return h("li", {}, row, sub);
    }));
  }
  if (!SESS.menu.length) side.append(h("p", { class: "muted pad" }, t("w.menu.empty")));
  else side.append(build(SESS.menu, 0));
  side.append(h("div", { class: "node help" + (TAB === "@help" ? " on" : ""), onclick: () => openNode({ id: "@help", page: "help" }) }, h("span", { class: "tg" }), h("span", { class: "lb" }, t("w.tab.help"))));
  side.querySelectorAll(".node[data-id]").forEach(r => r.classList.toggle("on", r.dataset.id === TAB));
}
function firstNode(nodes) { for (const n of nodes) { if (n.page) return n; const c = firstNode(n.children || []); if (c) return c; } return nodes[0] || null; }
function findNode(nodes, id) { for (const n of nodes) { if (n.id === id) return n; const c = findNode(n.children || [], id); if (c) return c; } return null; }
function openNode(n) {
  TAB = n.id; store("tab", n.id);
  document.querySelectorAll("#side .node").forEach(r => r.classList.toggle("on", r.dataset.id === n.id || (n.id === "@help" && r.classList.contains("help"))));
  const page = $("#page"); page.replaceChildren(h("p", { class: "muted" }, t("w.loading")));
  if (n.id !== "@help") page.dataset.node = n.id;
  const title = n.id === "@help" ? t("w.tab.help") : n.id;
  const wrap = body => page.replaceChildren(h("h2", { class: "ptitle" }, title), body);
  if (!n.page) { wrap(h("div", { class: "card" }, h("p", { class: "muted" }, t("w.ph.title")))); return; }
  const need = NEEDS[n.page];
  if (need && !SESS.vcenters.some(c => need.includes(c.type) && c.status === "connected")) { wrap(h("div", { class: "card" }, h("p", { class: "warn" }, t("w.page.unavailable", { types: need.map(x => t("w.type." + x)).join(" / ") })))); return; }
  const holder = h("div"); wrap(holder);
  Promise.resolve().then(() => PAGES[n.page](holder, n)).catch(e => holder.replaceChildren(h("p", { class: "err" }, errText(e))));
}
function openTab(k) { const n = k === "@help" ? { id: "@help", page: "help" } : (findNode(SESS.menu, k) || firstNode(SESS.menu)); if (n) openNode(n); else $("#page").replaceChildren(); }
function setLang(l) {
  LANG = l; store("lang", l); document.documentElement.lang = l; $("#lang").value = l; applyT(); document.title = t("w.title"); banners();
  if (SESS) { renderTabs(); openTab(TAB); } else { /* Login sichtbar */ }
}

// ---------------------------------------------------------------- Seiten
const PAGES = {};

// ---- Kapazitaet
PAGES.cap = async function (page) {
  const out = h("div"), reco = h("div"), info = h("p", { class: "muted" });
  const filt = h("input", { placeholder: t("w.cap.filter"), size: 22 });
  const tsel = h("select", {}, h("option", { value: "" }, t("w.cap.type")), ["vcenter", "scvmm", "hv"].map(x => h("option", { value: x }, t("w.type." + x))));
  const wl = h("select", { id: "c-wl" }, ["other", "windows", "linux", "vdi"].map(x => h("option", { value: x }, t("w.wl." + x))));
  let last = null;
  async function load(refresh) {
    const v = capVals("c-");
    out.replaceChildren(h("p", { class: "muted" }, t("w.loading")));
    const d = await GET("/api/capacity?" + qs({ cpu: $("#c-cpu").value, ram: $("#c-ram").value, count: $("#c-count").value, oc: v.oc, reserve: v.reserve, ht: v.ht ? 1 : 0, off: v.off ? 1 : 0, wl: wl.value, refresh: refresh ? 1 : 0 }));
    last = d; draw();
  }
  function draw() {
    if (!last) return;
    const d = last, q = filt.value.toLowerCase(), ty = tsel.value;
    const rows = d.rows.filter(r => (!ty || r.type === ty) && (!q || (r.vcenter + " " + r.cluster).toLowerCase().includes(q)));
    info.textContent = t("w.stand") + ": " + new Date(d.ts * 1000).toLocaleTimeString(LANG) + " - " + sizeText(d.size);
    reco.replaceChildren(d.recommend && d.recommend.length ? h("p", {}, h("b", {}, t("w.cap.reco") + ": "), d.recommend.map(r => `${r.vcenter} / ${r.cluster}`).join(", ")) : (wl.value !== "other" ? h("p", { class: "warn" }, t("w.cap.none")) : null));
    const cols = [
      { h: t("col.Server"), f: r => r.vcenter }, { h: t("w.platform"), f: r => typeTag(r.type), v: r => r.type }, { h: t("col.Cluster"), f: r => r.cluster + (r.mirror ? " (" + t("w.mirror") + ")" : "") },
      { h: t("col.Typ"), f: r => r.typ }, { h: t("col.Ratio"), f: r => h("a", { href: "#", title: t("btn.setratio.short"), onclick: ev => { ev.preventDefault(); setRatio(r); } }, r.ratio), v: r => r.ratio.slice(2) },
      { h: t("col.Ratio aktuell"), f: r => r.ratio_now, n: 1, v: r => r.ratio_now.slice(2) }, { h: t("col.Hosts"), f: r => r.hosts, n: 1 }, { h: t("col.Hosts aktiv"), f: r => r.hosts_active, n: 1 },
      { h: t("col.pCPU gesamt"), f: r => num(r.pcpu_total), n: 1 }, { h: t("col.pCPU N+1"), f: r => num(r.pcpu_n1), n: 1 }, { h: t("col.vCPU max"), f: r => num(r.vcpu_max), n: 1 },
      { h: t("col.vCPU belegt"), f: r => num(r.vcpu_used), n: 1 }, { h: t("col.vCPU frei"), f: r => num(r.vcpu_free), n: 1 }, { h: t("col.RAM gesamt GB"), f: r => num(r.ram_total), n: 1 },
      { h: t("col.RAM N+1 GB"), f: r => num(r.ram_n1), n: 1 }, { h: t("col.RAM belegt GB"), f: r => num(r.ram_used), n: 1 }, { h: t("col.RAM frei GB"), f: r => num(r.ram_free), n: 1 },
      { h: t("col.VMs"), f: r => r.vms, n: 1 }, { h: t("col.Max. VMs dieser Groesse"), f: r => r.max_vms, n: 1 },
      { h: t("col.Passt?"), f: r => h("span", { class: "tag " + r.fits }, t("w.fits." + r.fits)), v: r => r.fits },
      { h: "Platz.", f: r => h("span", { class: "tag " + r.place }, t("w.place." + r.place)), v: r => r.place },
    ];
    out.replaceChildren(errList(d.errors), mkTable(cols, rows, { rowClass: r => "r-" + r.fits }));
    last._rows = rows; last._cols = cols;
  }
  async function setRatio(r) {
    const v = prompt(t("w.ratio.prompt", { cluster: r.vcenter + "/" + r.cluster }), "");
    if (v === null) return;
    try { await POST("/api/ratio", { vc: r.vcenter, cluster: r.cluster, ratio: v.trim() === "" ? null : Number(v) }); await load(false); } catch (e) { alert(errText(e)); }
  }
  const go = ref => load(ref).catch(e => out.replaceChildren(h("p", { class: "err" }, errText(e))));
  page.replaceChildren(h("div", { class: "card" },
    h("h3", {}, t("w.cap.need")),
    h("div", { class: "row" }, sizeInputs("c-", 4, 16), h("label", {}, t("lbl.count"), h("input", { id: "c-count", type: "number", min: 1, value: 1 })), h("label", {}, t("w.cap.wl"), wl)),
    h("div", { class: "row" }, capOpts("c-"), h("button", { class: "primary", onclick: () => go(false) }, t("btn.checkcap")), h("button", { onclick: () => go(true) }, t("btn.refresh")),
      h("button", { onclick: () => last && csvDownload("kapazitaet.csv", last._cols.map(c => c.h), last._rows.map(r => last._cols.map(c => c.v ? c.v(r) : (typeof c.f(r) === "object" ? c.f(r).textContent : c.f(r)))) ) }, t("btn.csv"))),
    h("p", { class: "muted" }, t("w.cap.hint")), info, reco),
    h("div", { class: "card" }, h("div", { class: "row" }, h("label", {}, t("lbl.search"), filt), h("label", {}, t("col.Typ"), tsel)), out));
  filt.addEventListener("input", draw); tsel.addEventListener("change", draw);
  ["c-cpu", "c-ram", "c-count"].forEach(i => $("#" + i).addEventListener("change", () => go(false)));
  wl.addEventListener("change", () => go(false));
  await go(false);
};

// ---- VM anpassen
PAGES.resize = async function (page, node) {
  const list = h("div"), det = h("div"), res = h("div");
  let sel = null, checked = false;
  const q = h("input", { id: "r-q", placeholder: t("w.rs.search"), size: 28 });
  async function search() {
    if (q.value.trim().length < 2) { list.replaceChildren(h("p", { class: "warn" }, t("w.err.query_too_short"))); return; }
    list.replaceChildren(h("p", { class: "muted" }, t("w.loading")));
    const d = await GET("/api/vms?" + qs({ q: q.value.trim(), scope: (node && node.scope) || "" }));
    list.replaceChildren(errList(d.errors), mkTable([
      { h: t("col.Server"), f: r => r.vc }, { h: t("w.platform"), f: r => typeTag(r.type), v: r => r.type }, { h: t("lbl.vmname").replace(":", ""), f: r => r.name }, { h: t("col.Cluster"), f: r => r.cluster || "-" },
      { h: "vCPU", f: r => r.cpu, n: 1 }, { h: "RAM GB", f: r => num(r.ram_gb, 1), n: 1 }, { h: t("col.Status"), f: r => r.power === "poweredOn" ? "ON" : "OFF" },
    ], d.vms, { onRow: pick }));
  }
  function pick(vm) {
    sel = vm; checked = false; res.replaceChildren();
    const offOnly = vm.type === "hv";
    det.replaceChildren(h("div", { class: "card" }, h("h3", {}, vm.name),
      h("div", { class: "kv" }, h("b", {}, t("col.Server") + " / " + t("col.Cluster")), vm.vc + " / " + (vm.cluster || "-"), h("b", {}, t("w.rs.current")), `${vm.cpu} vCPU / ${num(vm.ram_gb, 1)} GB`),
      h("h3", { style: "margin-top:12px" }, t("w.rs.new")),
      h("div", { class: "row" }, sizeInputs("r-", vm.cpu, Math.round(vm.ram_gb))), h("div", { class: "row" }, capOpts("r-")),
      vm.power === "poweredOn" ? h("div", {}, h("label", {}, t("w.rs.mode"), h("select", { id: "r-mode", disabled: offOnly },
        h("option", { value: "online" }, t("w.rs.online")), h("option", { value: "offline", selected: offOnly || vm.type !== "vcenter" && !vm.hotadd_cpu }, t("w.rs.offline")))),
        offOnly ? h("p", { class: "muted" }, t("w.rs.hvoffline")) : null) : null,
      h("div", { class: "row" }, h("button", { class: "primary", onclick: () => check().catch(e => res.replaceChildren(h("p", { class: "err" }, errText(e)))) }, t("w.rs.check")))));
    if (offOnly || vm.power === "poweredOn") { const m = $("#r-mode"); if (m && offOnly) m.value = "offline"; }
  }
  function body() { const v = capVals("r-"); return { vc: sel.vc, vm_id: sel.id, cpu: +$("#r-cpu").value, ram: +$("#r-ram").value, oc: v.oc, reserve: v.reserve, ht: v.ht, off: v.off, mode: $("#r-mode") ? $("#r-mode").value : "online" }; }
  async function check() {
    const d = await POST("/api/vm/check", body()); checked = true;
    const rows = d.rows.map(r => ({ k: r.key, cur: r.cur, nw: r.new, free0: r.free_before, free1: r.free_after, ok: r.result }));
    res.replaceChildren(h("div", { class: "card" },
      h("p", { class: d.fits ? "ok" : "err" }, d.fits ? t("w.rs.fits") : t("w.rs.nofit")),
      mkTable([{ h: t("w.rs.metric"), f: r => t("w.rs.k." + r.k) }, { h: t("rs.cur"), f: r => num(r.cur), n: 1 }, { h: t("rs.new"), f: r => num(r.nw), n: 1 }, { h: t("rs.freeincl"), f: r => num(r.free0), n: 1 }, { h: t("rs.after"), f: r => num(r.free1), n: 1 },
        { h: "", f: r => h("span", { class: "tag " + (r.ok === "OK" ? "OK" : "MISSING") }, t("w.rs.res." + r.ok)) }], rows),
      d.hints.length ? h("ul", { class: "msgs" }, d.hints.map(x => h("li", { class: "w" }, pcMsg(x)))) : null,
      h("div", { class: "row" }, changeField("r-chg"), h("button", { class: "danger", disabled: !d.fits || !META.write, onclick: apply }, t("w.rs.apply")))));
  }
  async function apply() {
    const c = needChange("r-chg"); if (!c) return;
    const b = body(); const off = sel.power === "poweredOn" && b.mode === "offline";
    if (!confirm(t("w.rs.confirm", { vm: sel.name, cpu: b.cpu, ram: b.ram, off: off ? t("w.rs.offtxt") : "" }))) return;
    const logEl = h("ul", { class: "msgs" }); res.append(logEl);
    try {
      const d = await POST("/api/vm/resize", Object.assign(b, { change: c }));
      if (d.job) {
        for (;;) {
          const j = await GET("/api/jobs?id=" + d.job);
          logEl.replaceChildren(...j.steps.map(s => h("li", {}, msg("w.job.", s.code, s.args))));
          if (j.state !== "running") { logEl.append(h("li", { class: j.state === "done" ? "ok" : "err" }, j.state === "done" ? t("w.rs.ok.done", { vm: sel.name }) : t("w.failed.x", { msg: j.error }))); break; }
          await sleep(2000);
        }
      } else logEl.append(h("li", { class: "ok" }, t("w.rs.ok.done", { vm: sel.name })));
    } catch (e) { logEl.append(h("li", { class: "err" }, errText(e))); }
  }
  q.addEventListener("keydown", e => { if (e.key === "Enter") search().catch(x => list.replaceChildren(h("p", { class: "err" }, errText(x)))); });
  page.replaceChildren(h("div", { class: "card" }, h("div", { class: "row" }, h("label", {}, t("lbl.search"), q), h("button", { class: "primary", onclick: () => search().catch(x => list.replaceChildren(h("p", { class: "err" }, errText(x)))) }, t("btn.search")))),
    h("div", { class: "split" }, h("div", { class: "card" }, list), h("div", {}, det, res)));
};

// ---- Deployment
PAGES.deploy = async function (page, node) {
  const ov = await GET("/api/deploy/overview");
  const servers = ov.vcenters;
  if (!servers.length) { page.replaceChildren(errList(ov.errors) || h("p", {}, t("w.nodata"))); return; }
  const srv = h("select", { id: "d-srv" }, servers.map(s => h("option", { value: s.vc }, `${s.vc} (${t("w.type." + s.type)})`)));
  const cl = h("select", { id: "d-cl" }), tpl = h("select", { id: "d-tpl" }), ds = h("select", { id: "d-ds" }), net = h("select", { id: "d-net" }), fol = h("select", { id: "d-fol" });
  const tplf = h("input", { id: "d-tplf", size: 36 }), gen = h("select", { id: "d-gen" }, h("option", { value: 2 }, "2"), h("option", { value: 1 }, "1"));
  const spec = h("select", { id: "d-spec" }), ha = h("input", { id: "d-ha", type: "checkbox" }), thin = h("input", { id: "d-thin", type: "checkbox" }), pw = h("input", { id: "d-pw", type: "checkbox" });
  const names = h("textarea", { id: "d-names", placeholder: "srv-app-01\nsrv-app-02" }), wl = h("select", { id: "d-wl" }, ["other", "windows", "linux", "vdi"].map(x => h("option", { value: x }, t("w.wl." + x))));
  const pre = h("input", { id: "d-pre", size: 14 }), start = h("input", { id: "d-start", type: "number", value: 1, min: 0 }), cnt = h("input", { id: "d-cnt", type: "number", value: 1, min: 1, max: 200 }), digits = h("input", { id: "d-dig", type: "number", value: 2, min: 1, max: 6 });
  const resEl = h("div"), logEl = h("div"), vcOnly = h("div", { class: "row" }), psOnly = h("div", { class: "row" });
  let opts = null;
  const cur = () => servers.find(s => s.vc === srv.value);
  const fill = (sel, arr, f) => sel.replaceChildren(...arr.map(x => h("option", { value: f ? f(x).v : x }, f ? f(x).l : x)));
  function kindUi() {
    const c = cur(), isV = c.type === "vcenter";
    vcOnly.hidden = !isV; psOnly.hidden = isV;
    fill(cl, c.clusters); fill(spec, [""].concat(c.specs || []), x => ({ v: x, l: x || "-" }));
    loadOpts().catch(e => resEl.replaceChildren(h("p", { class: "err" }, errText(e))));
  }
  async function loadOpts() {
    const c = cur(); if (!cl.value) return;
    opts = await GET("/api/deploy/options?" + qs({ vc: c.vc, cluster: cl.value, tpl_folder: c.type === "vcenter" ? "" : tplf.value }));
    let tl = opts.templates;
    try { if (node && node.template_regex) tl = tl.filter(x => new RegExp(node.template_regex, "i").test(x)); if (node && node.template_exclude) tl = tl.filter(x => !new RegExp(node.template_exclude, "i").test(x)); } catch (e) { /* ungueltiges Muster ignorieren */ }
    fill(tpl, tl); fill(net, [""].concat(opts.networks || []), x => ({ v: x, l: x || "-" }));
    fill(ds, opts.datastores, x => ({ v: x.name, l: `${x.name}  (${num(x.free_gb)} / ${num(x.cap_gb)} GB)` }));
    fill(fol, opts.folders || [], x => ({ v: x.id, l: x.path }));
    if (c.type !== "vcenter") { if (opts.tpl_folder) tplf.value = opts.tpl_folder; else if (!tplf.value) tplf.value = SESS.tpl_folder || ""; ha.disabled = !opts.is_cluster; if (!opts.is_cluster) ha.checked = false; }
    if (tpl.value) wl.value = guess(tpl.value);
  }
  const guess = n => { n = n.toLowerCase(); return /vdi|horizon|desktop/.test(n) ? "vdi" : /win|w2k|server20/.test(n) ? "windows" : /linux|rhel|redhat|centos|rocky|alma|ubuntu|debian|sles|suse|oel|oracle/.test(n) ? "linux" : "other"; };
  function genNames() { const n = +cnt.value, s = +start.value, d = +digits.value; names.value = Array.from({ length: n }, (_, i) => pre.value + String(s + i).padStart(d, "0")).join("\n"); }
  function req() {
    const v = capVals("d-"), list = names.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    return { vc: srv.value, cluster: cl.value, template: tpl.value, datastore: ds.value, folder: fol.value, network: net.value, spec: spec.value, cpu: +$("#d-cpu").value, ram: +$("#d-ram").value,
      names: list, thin: thin.checked, power: pw.checked, ha: ha.checked, generation: gen.value, tpl_folder: tplf.value, wl: wl.value, oc: v.oc, reserve: v.reserve, ht: v.ht, off: v.off };
  }
  let okCheck = false;
  async function check() {
    const r = req(); const d = await POST("/api/deploy/check", r); okCheck = !d.problems.length;
    resEl.replaceChildren(h("div", { class: "card" },
      !d.problems.length && !d.warnings.length ? h("p", { class: "ok" }, t("w.dp.check.ok")) : null,
      d.problems.length ? [h("b", {}, t("w.dp.problems")), h("ul", { class: "msgs" }, d.problems.map(m => h("li", { class: "p" }, pcMsg(m))))] : null,
      d.warnings.length ? [h("b", {}, t("w.dp.warnings")), h("ul", { class: "msgs" }, d.warnings.map(m => h("li", { class: "w" }, pcMsg(m))))] : null,
      h("p", { class: "muted" }, sizeText(d.size)),
      h("div", { class: "row" }, changeField("d-chg"), h("button", { class: "danger", disabled: !okCheck || !META.write, onclick: create }, t("btn.deploy")))));
  }
  async function create() {
    const c = needChange("d-chg"); if (!c) return; const r = req();
    if (!confirm(t("w.dp.confirm", { n: r.names.length, tpl: r.template, names: r.names.join(", "), cpu: r.cpu, ram: r.ram, cluster: r.cluster, ds: r.ds || r.datastore }))) return;
    logEl.replaceChildren(); const ul = h("ul", { class: "msgs" }); logEl.append(ul);
    for (const n of r.names) {
      const li = h("li", {}, n + " ..."); ul.append(li);
      try { await POST("/api/deploy/vm", Object.assign({}, r, { names: [n], name: n, change: c })); li.className = "ok"; li.textContent = t("w.dp.created", { name: n }); }
      catch (e) { li.className = "err"; li.textContent = t("w.dp.failedvm", { name: n, msg: errText(e) }); }
    }
  }
  const safe = fn => () => fn().catch(e => resEl.replaceChildren(h("p", { class: "err" }, errText(e))));
  vcOnly.append(h("label", {}, t("w.dp.folder"), fol), h("label", {}, "Spec", spec), h("label", { class: "inline" }, thin, t("w.dp.thin")));
  psOnly.append(h("label", {}, t("lbl.tplfolder"), tplf), h("label", {}, t("lbl.generation"), gen), h("label", { class: "inline" }, ha, t("chk.ha")));
  page.replaceChildren(h("div", { class: "card" },
    h("div", { class: "row" }, h("label", {}, t("lbl.server"), srv), h("label", {}, t("lbl.cluster"), cl), h("label", {}, t("lbl.template"), tpl), h("label", {}, t("lbl.store"), ds), h("label", {}, t("lbl.network"), net)),
    h("p", { class: "muted" }, t("w.dp.tplhint")), vcOnly, psOnly,
    h("div", { class: "row" }, sizeInputs("d-", 2, 8), h("label", {}, t("w.cap.wl"), wl), h("label", { class: "inline" }, pw, t("chk.poweron"))), h("div", { class: "row" }, capOpts("d-")),
    h("h3", {}, t("w.dp.names")),
    h("div", { class: "row" }, h("label", {}, t("lbl.prefix"), pre), h("label", {}, t("lbl.startdigits"), start), h("label", {}, "#", digits), h("label", {}, t("lbl.count"), cnt), h("button", { onclick: genNames }, t("w.dp.gen"))),
    names, h("p", { class: "muted" }, t("lbl.notes")),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: safe(check) }, t("btn.check")))), resEl, logEl);
  srv.addEventListener("change", kindUi); cl.addEventListener("change", safe(loadOpts)); tplf.addEventListener("change", safe(loadOpts));
  tpl.addEventListener("change", () => { wl.value = guess(tpl.value); });
  kindUi();
};

// ---- Rollen
PAGES.roles = async function (page) {
  const out = h("div"), det = h("div"), adBox = h("div"), plans = h("div");
  let data = null, selRows = new Set(), cur = null;
  const cond = h("input", { type: "checkbox", id: "ro-cond" }), flt = h("input", { size: 20, placeholder: t("lbl.search") });
  const tsel = h("select", {}, h("option", { value: "" }, t("w.cap.type")), ["vcenter", "scvmm", "hv"].map(x => h("option", { value: x }, t("w.type." + x))));
  async function load(refresh) {
    out.replaceChildren(h("p", { class: "muted" }, t("w.loading")));
    data = await GET("/api/roles?" + qs({ cond: cond.checked ? 1 : 0, refresh: refresh ? 1 : 0 })); selRows.clear(); draw();
  }
  const key = r => r.vcenter + "|" + r.role;
  function draw() {
    if (!data) return; const q = flt.value.toLowerCase(), ty = tsel.value;
    const rows = data.rows.filter(r => (!ty || r.type === ty) && (!q || (r.vcenter + " " + r.role + " " + r.assignments).toLowerCase().includes(q)));
    const fixable = r => (r.kind === "Matrix") && (r.status === "MISSING" || r.status === "DIFFERENT");
    const cols = [
      { h: "", f: r => fixable(r) ? h("input", { type: "checkbox", checked: selRows.has(key(r)), onclick: ev => { ev.stopPropagation(); ev.target.checked ? selRows.add(key(r)) : selRows.delete(key(r)); } }) : "" },
      { h: t("col.Server"), f: r => r.vcenter }, { h: t("w.platform"), f: r => typeTag(r.type), v: r => r.type }, { h: t("col.Rolle"), f: r => r.role },
      { h: t("col.Typ"), f: r => t("w.ro.k." + r.kind) }, { h: t("col.Status"), f: r => h("span", { class: "tag " + r.status }, t("w.ro.st." + r.status)), v: r => r.status },
    ];
    cols.push({ h: t("col.Zuweisungen"), f: r => r.assignments });
    cols.push({ h: "Δ", f: r => r.type === "vcenter" ? (r.kind === "Matrix" ? `-${r.missing} / +${r.extra}` : "") : (r.type === "scvmm" ? (r.profile_have && r.profile_want && r.profile_have !== r.profile_want ? `${r.profile_have} → ${r.profile_want}` : r.profile_have) : "") });
    out.replaceChildren(errList(data.errors), mkTable(cols, rows, { onRow: showDetail }));
  }
  async function showDetail(r) {
    cur = r;
    const d = await GET("/api/roles/detail?" + qs({ vc: r.vcenter, role: r.role }));
    const kv = h("div", { class: "kv" }, h("b", {}, t("col.Server")), r.vcenter, h("b", {}, t("col.Rolle")), r.role, h("b", {}, t("col.Status")), t("w.ro.st." + r.status));
    const notes = (d.notes || []).map(n => h("p", { class: "warn" }, msg("w.ro.", n, {})));
    const members = h("ul", { class: "msgs" }, (d.assign_items || []).map(a => h("li", {}, a.principal + (a.entity && a.entity !== "SCVMM" ? " @ " + a.entity : ""), " ",
      META.write ? h("button", { class: "small", onclick: () => remove(r, a) }, "×") : null)));
    const nodes = d.nodes ? mkTable([{ h: t("w.ro.nodes"), f: x => x[0] }, { h: t("col.Zuweisungen"), f: x => x[1].join("; ") }], Object.entries(d.nodes)) : null;
    const privs = d.missing && d.missing.length ? h("details", {}, h("summary", {}, `Privileges: -${d.missing.length}` + (d.extra ? ` / +${d.extra.length}` : "")), h("pre", { class: "log" }, d.missing.map(x => "- " + x).concat((d.extra || []).map(x => "+ " + x)).join("\n"))) : null;
    det.replaceChildren(h("div", { class: "card" }, h("h3", {}, t("w.ro.detail")), kv, notes, h("p", {}, h("b", {}, t("col.Zuweisungen") + " (" + (d.assign_items || []).length + ")")), members, nodes, privs));
    adBox.replaceChildren(assignUi(r));
  }
  function assignUi(r) {
    if (r.kind === "Other" && r.type === "scvmm" || !META.write) { /* trotzdem moeglich fuer bestehende Rollen */ }
    const who = h("input", { id: "ro-who", size: 30, placeholder: "DOMAIN\\group" }), dom = h("select", {}), q = h("input", { size: 16, placeholder: t("btn.search") }), res = h("div"), prop = h("input", { type: "checkbox", id: "ro-prop" });
    const flow = async fn => { try { await fn(); } catch (e) { alert(errText(e)); } };
    GET("/api/ad/domains?vc=" + encodeURIComponent(r.vcenter)).then(d => dom.replaceChildren(...d.domains.map(x => h("option", { value: x }, x)))).catch(() => { });
    const doSearch = () => flow(async () => {
      const d = await GET("/api/ad/groups?" + qs({ vc: r.vcenter, domain: dom.value, q: q.value }));
      res.replaceChildren(h("ul", { class: "msgs" }, d.groups.map(g => h("li", {}, h("a", { href: "#", onclick: ev => { ev.preventDefault(); who.value = g.principal; } }, g.principal), " ", h("span", { class: "muted" }, g.full_name || "")))));
    });
    return h("div", { class: "card" }, h("h3", {}, t("w.ro.assign")), h("div", { class: "row" }, h("label", {}, t("lbl.domain"), dom), h("label", {}, t("w.ro.adsearch"), q), h("button", { onclick: doSearch }, t("btn.search"))), res,
      h("div", { class: "row" }, h("label", {}, t("w.ro.principal"), who), r.type === "vcenter" ? h("label", { class: "inline" }, prop, t("w.ro.propagate")) : null),
      h("div", { class: "row" }, changeField("ro-chg"), h("button", { disabled: !META.write, onclick: () => flow(() => assign(r, who.value.trim(), prop.checked)) }, t("w.ro.assign"))));
  }
  async function assign(r, who, propagate) {
    if (!who) return; const c = needChange("ro-chg"); if (!c) return;
    const base = { vc: r.vcenter, role: r.role, principal: who, propagate };
    const pv = await POST("/api/roles/assign", Object.assign({ preview: true }, base));
    if (pv.plan.action === "same") { alert(t("w.ro.act.same")); return; }
    if (!confirm(t("w.ro.confirmassign", { g: who, r: r.role, s: r.vcenter }) + "\n(" + t("w.ro.act." + pv.plan.action) + (pv.plan.old_role ? ": " + pv.plan.old_role : "") + ")")) return;
    await POST("/api/roles/assign", Object.assign({ change: c }, base)); await load(true); await showDetail(r).catch(() => { });
  }
  async function remove(r, a) {
    const c = needChange("ro-chg"); if (!c) return;
    if (!confirm(t("w.ro.confirmremove", { g: a.principal, r: r.role, s: r.vcenter }))) return;
    try { await POST("/api/roles/remove", { vc: r.vcenter, role: r.role, principal: a.principal, group: a.group, entity_ref: a.entity_ref, change: c }); await load(true); } catch (e) { alert(errText(e)); }
  }
  async function applyRoles(all) {
    const c = needChange("ro-chg0"); if (!c) return;
    const items = data.rows.filter(r => r.kind === "Matrix" && (r.status === "MISSING" || r.status === "DIFFERENT") && (all || selRows.has(key(r)))).map(r => ({ vc: r.vcenter, role: r.role }));
    if (!items.length) { alert(t("w.ro.noselect")); return; }
    if (!confirm(t("w.ro.confirmapply", { n: items.length }))) return;
    const d = await POST("/api/roles/apply", { items, change: c });
    const ok = d.results.filter(x => x.ok).length;
    plans.replaceChildren(h("div", { class: "card" }, h("p", { class: ok === d.results.length ? "ok" : "warn" }, t("w.ro.result", { ok, n: d.results.length })),
      h("ul", { class: "msgs" }, d.results.filter(x => !x.ok).map(x => h("li", { class: "err" }, `${x.vc} / ${x.role}: ` + (has("w.ro." + x.message) ? t("w.ro." + x.message) : x.message))))));
    await load(true);
  }
  async function assignAll() {
    const who = $("#ra-who").value.trim(); if (!who) return;
    const base = { principal: who, role: $("#ra-role").value, propagate: $("#ra-prop").checked };
    const pv = await POST("/api/roles/assign_all", base);
    const show = (pl, done) => plans.replaceChildren(h("div", { class: "card" }, mkTable([{ h: t("col.Server"), f: p => p.vc }, { h: t("col.Rolle"), f: p => p.role || "" }, { h: t("col.Status"), f: p => t("w.ro.act." + p.action) + (p.old_role ? " (" + p.old_role + ")" : "") },
      { h: "", f: p => p.ok === true ? "✔" : p.ok === false ? (p.message || "✘") : "" }], pl)));
    show(pv.plans);
    if (!pv.plans.some(p => p.action === "new" || p.action === "replace")) return;
    const c = needChange("ro-chg0"); if (!c) return;
    if (!confirm(t("w.ro.assignall") + ": " + who + " / " + base.role + " (" + pv.plans.filter(p => p.action === "new" || p.action === "replace").length + ")")) return;
    const ex = await POST("/api/roles/assign_all", Object.assign({ execute: true, change: c }, base)); show(ex.plans); await load(true);
  }
  const wrap = fn => () => fn().catch(e => alert(errText(e)));
  page.replaceChildren(h("div", { class: "card" },
    h("div", { class: "row" }, h("label", { class: "inline" }, cond, t("w.ro.matrixonly")), h("button", { class: "primary", onclick: () => load(true).catch(e => out.replaceChildren(h("p", { class: "err" }, errText(e)))) }, t("btn.refresh")),
      h("label", {}, t("lbl.search"), flt), h("label", {}, t("col.Typ"), tsel)),
    h("div", { class: "row" }, changeField("ro-chg0"), h("button", { disabled: !META.write, onclick: wrap(() => applyRoles(false)) }, t("w.ro.apply")), h("button", { disabled: !META.write, onclick: wrap(() => applyRoles(true)) }, t("w.ro.applyall"))),
    h("p", { class: "muted" }, t("w.ro.hvnote"))),
    plans, h("div", { class: "split" }, h("div", { class: "card" }, out), h("div", {}, det, adBox)),
    h("div", { class: "card" }, h("h3", {}, t("w.ro.assignall")), h("div", { class: "row" },
      h("label", {}, t("w.ro.func"), h("select", { id: "ra-role" }, SESS.role_defs.map(x => h("option", { value: x }, x)))), h("label", {}, t("w.ro.principal"), h("input", { id: "ra-who", size: 30 })),
      h("label", { class: "inline" }, h("input", { id: "ra-prop", type: "checkbox" }), t("w.ro.propagate")), h("button", { disabled: !META.write, onclick: wrap(assignAll) }, t("w.ro.plan") + " / " + t("w.ro.exec")))));
  flt.addEventListener("input", draw); tsel.addEventListener("change", draw);
  await load(false);
};

// ---- Affinitaet (nur SCVMM)
PAGES.aff = async function (page) {
  const d0 = await GET("/api/aff/clusters");
  if (!d0.vcenters.length) { page.replaceChildren(errList(d0.errors) || h("p", {}, t("w.nodata"))); return; }
  const srv = h("select", {}, d0.vcenters.map(v => h("option", { value: v.vc }, v.vc))), cl = h("select"), vmsEl = h("div"), rulesEl = h("div"), outEl = h("div");
  const name = h("input", { id: "af-name", size: 30 }), mode = h("select", { id: "af-mode" }, h("option", { value: "separate" }, t("aff.Separate")), h("option", { value: "together" }, t("aff.Together")));
  const flt = h("input", { placeholder: t("lbl.search"), size: 18 });
  let st = null; const picked = new Set();
  const cur = () => d0.vcenters.find(v => v.vc === srv.value);
  const fillCl = () => { cl.replaceChildren(...cur().clusters.map(c => h("option", { value: c }, c))); };
  async function load() {
    st = await GET("/api/aff/state?" + qs({ vc: srv.value, cluster: cl.value })); picked.clear(); drawVms(); drawRules();
    outEl.replaceChildren(st.cluster_mode === "None" ? h("p", { class: "warn" }, t("w.af.noaff")) : null);
  }
  function drawVms() {
    const q = flt.value.toLowerCase(), rows = st.vms.filter(v => !q || v.name.toLowerCase().includes(q));
    vmsEl.replaceChildren(mkTable([{ h: "", f: v => h("input", { type: "checkbox", checked: picked.has(v.id), onclick: e => { e.target.checked ? picked.add(v.id) : picked.delete(v.id); } }) }, { h: "VM", f: v => v.name }, { h: t("w.af.host"), f: v => v.host },
      { h: t("aff.KindAs"), f: v => (v.availability_sets || []).join(", ") }], rows));
  }
  function drawRules() {
    rulesEl.replaceChildren(h("h3", {}, t("w.af.rules")), mkTable([{ h: t("aff.ColType"), f: r => r.kind === "AS" ? t("aff.KindAs") : t("aff.KindCl") }, { h: t("aff.ColName"), f: r => r.name },
      { h: t("aff.ColMode"), f: r => r.rule_type === "SameNode" ? t("aff.ModeTogether") : t("aff.ModeSeparate") },
      { h: t("w.af.members"), f: r => r.members.map(m => h("span", { class: "tag", style: "margin-right:4px" }, m, META.write ? h("a", { href: "#", title: t("w.af.removevm"), style: "margin-left:4px", onclick: ev => { ev.preventDefault(); removeVm(r, m); } }, "×") : null)) },
      { h: "", f: r => r.kind === "CL" && META.write ? h("button", { class: "small", onclick: () => delRule(r) }, t("w.af.delrule")) : "" }], st.rules, { onRow: r => { name.value = r.name; mode.value = r.kind === "AS" ? "separate" : "together"; } }));
  }
  const safe = fn => async (...a) => { try { await fn(...a); } catch (e) { alert(errText(e)); } };
  const removeVm = safe(async (r, vmName) => {
    const c = needChange("af-chg"); if (!c) return; if (!confirm(t("aff.ConfirmRemove", [1, r.name]))) return;
    const v = st.vms.find(x => x.name === vmName);
    await POST("/api/aff/remove", { vc: srv.value, cluster: cl.value, kind: r.kind, name: r.name, vm: vmName, vm_id: v ? v.id : "", change: c }); await load();
  });
  const delRule = safe(async r => {
    const c = needChange("af-chg"); if (!c) return; if (!confirm(t("w.af.confirmdel", { n: r.name }))) return;
    await POST("/api/aff/delete_rule", { vc: srv.value, cluster: cl.value, name: r.name, change: c }); await load();
  });
  const apply = safe(async () => {
    const ids = [...picked], n = name.value.trim();
    if (ids.length < 2 || !n) { alert(t("w.af.need2")); return; }
    const c = needChange("af-chg"); if (!c) return;
    const body = { vc: srv.value, cluster: cl.value, vm_ids: ids, mode: mode.value, name: n };
    const chk = await POST("/api/aff/check", body); let force = false;
    if (chk.conflicts.length) {
      if (!confirm(t("w.af.conflict") + "\n" + chk.conflicts.map(x => `${x.name} (${x.vms.join(", ")})`).join("\n") + "\n\n" + t("w.af.force") + "?")) return;
      force = true;
    }
    if (!confirm(t("w.af.confirmapply", { n, mode: mode.value === "together" ? t("aff.ModeTogether") : t("aff.ModeSeparate"), c: ids.length }))) return;
    const d = await POST("/api/aff/apply", Object.assign({ change: c, force }, body));
    outEl.replaceChildren(h("ul", { class: "msgs" }, d.log.map(x => h("li", { class: x.k === "Error" || x.k === "GroupMissing" ? "w" : "" }, msg("w.af.log.", x.k, { a: x.a, b: x.b })))),
      h("p", { class: "muted" }, t("w.af.hint." + mode.value)));
    await load();
  });
  srv.addEventListener("change", () => { fillCl(); safe(load)(); }); cl.addEventListener("change", safe(load)); flt.addEventListener("input", () => st && drawVms());
  fillCl();
  page.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, t("w.af.intro")),
    h("div", { class: "row" }, h("label", {}, t("aff.Vmm"), srv), h("label", {}, t("aff.Cluster"), cl), h("button", { onclick: safe(load) }, t("aff.Reload")), h("label", {}, t("lbl.search"), flt),
      h("button", { onclick: () => { st.vms.forEach(v => picked.add(v.id)); drawVms(); } }, t("aff.SelectAll")), h("button", { onclick: () => { picked.clear(); drawVms(); } }, t("aff.SelectNone")))),
    h("div", { class: "split" }, h("div", { class: "card" }, vmsEl), h("div", { class: "card" }, h("h3", {}, t("aff.Mode")), h("label", {}, t("aff.Mode"), mode), h("label", {}, t("aff.RuleName"), name),
      h("div", { class: "row" }, changeField("af-chg"), h("button", { class: "primary", disabled: !META.write, onclick: apply }, t("aff.Apply"))), outEl)),
    h("div", { class: "card" }, rulesEl));
  await load().catch(e => outEl.replaceChildren(h("p", { class: "err" }, errText(e))));
};

// ---- NetBox -> SCVMM
PAGES.nb = async function (page) {
  const st = await GET("/api/nb/status");
  if (!st.configured) { page.replaceChildren(h("div", { class: "card" }, h("p", { class: "warn" }, t("w.nb.notconf")))); return; }
  const scvmms = connsOf(["scvmm"]);
  if (!scvmms.length) { page.replaceChildren(h("div", { class: "card" }, h("p", { class: "warn" }, t("w.nb.noscvmm")))); return; }
  const srv = h("select", { id: "nb-srv" }, scvmms.map(c => h("option", { value: c.name }, c.name)));
  const inp = h("input", { id: "nb-in", size: 40, placeholder: "120 130 140" }), mode = h("select", { id: "nb-mode" }, ["vid", "id", "name"].map(m => h("option", { value: m }, t("nb.mode." + m))));
  const upl = h("input", { id: "nb-upl", size: 40, value: (SESS.uplinks || []).join(", ") });
  const tbl = h("div"), msgs = h("div"), outEl = h("div"); let rows = [], sel = new Set();
  const safe = fn => async () => { try { await fn(); } catch (e) { outEl.replaceChildren(h("p", { class: "err" }, errText(e))); } };
  function draw() {
    tbl.replaceChildren(mkTable([{ h: "", f: r => r.ok ? h("input", { type: "checkbox", checked: sel.has(r.id), onclick: e => { e.target.checked ? sel.add(r.id) : sel.delete(r.id); } }) : "" },
      { h: t("col.NetboxID"), f: r => r.id }, { h: t("col.Tenant"), f: r => r.tenant }, { h: t("col.Name"), f: r => r.name }, { h: t("col.VID"), f: r => r.vid, n: 1 }, { h: t("col.Prefix"), f: r => r.prefix },
      { h: t("col.Status"), f: r => r.status }, { h: t("col.Role"), f: r => r.role }, { h: t("col.Group"), f: r => r.group }, { h: t("col.Desc"), f: r => r.description }], rows, { rowClass: r => r.ok ? "" : "muted" }));
  }
  const chosen = () => rows.filter(r => sel.has(r.id)).map(r => ({ tenant: r.tenant, name: r.name, vid: r.vid, prefix: r.prefix }));
  const test = safe(async () => { const d = await POST("/api/nb/test"); outEl.replaceChildren(h("p", { class: "ok" }, t("w.nb.testok", { v: d.version }))); });
  const load = safe(async () => {
    const d = await POST("/api/nb/load", { input: inp.value, mode: mode.value }); rows = d.rows; sel = new Set(rows.filter(r => r.ok).map(r => r.id)); draw();
    msgs.replaceChildren(h("ul", { class: "msgs" }, d.messages.map(m => h("li", { class: "w" }, msg("w.nb.msg.", m.code, m)))), h("p", { class: "muted" }, t("nb.loaded", [rows.length])));
  });
  const check = safe(async () => {
    const c = chosen(); if (!c.length) { alert(t("nb.nosel")); return; }
    const d = await POST("/api/nb/check", { vc: srv.value, rows: c });
    outEl.replaceChildren(h("p", {}, d.existing.length ? t("w.nb.existing", { x: d.existing.join(", ") }) : t("w.dp.check.ok")),
      mkTable([{ h: t("w.nb.names"), f: n => `${n.ln} | ${n.site} | ${n.vmnet} | ${n.pool}` }, { h: t("col.Prefix"), f: n => `${n.prefix} (${n.first} - ${n.last})` }], d.networks));
  });
  const create = safe(async () => {
    const c = chosen(); if (!c.length) { alert(t("nb.nosel")); return; }
    const ch = needChange("nb-chg"); if (!ch) return; if (!confirm(t("w.nb.confirm", { n: c.length, s: srv.value }))) return;
    const d = await POST("/api/nb/create", { vc: srv.value, rows: c, uplinks: upl.value.split(",").map(x => x.trim()).filter(Boolean), change: ch });
    outEl.replaceChildren(h("ul", { class: "msgs" }, d.log.map(x => h("li", { class: x.k === "uplinkmissing" || x.k === "exists" ? "w" : "ok" }, msg("w.nb.log.", x.k, { a: x.a })))));
  });
  page.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, t("w.nb.intro")), h("p", { class: "muted" }, st.url),
    h("div", { class: "row" }, h("button", { onclick: test }, t("w.nb.test"))),
    h("div", { class: "row" }, h("label", {}, t("w.nb.input"), inp), h("label", {}, t("w.nb.mode"), mode), h("button", { class: "primary", onclick: load }, t("w.nb.load")))), msgs,
    h("div", { class: "card" }, tbl), h("div", { class: "card" }, h("div", { class: "row" }, h("label", {}, t("w.nb.scvmm"), srv), h("label", {}, t("w.nb.uplinks"), upl), h("button", { onclick: check }, t("w.nb.check"))),
      h("div", { class: "row" }, changeField("nb-chg"), h("button", { class: "danger", disabled: !META.write, onclick: create }, t("w.nb.createsel")))), h("div", { class: "card" }, outEl));
};

// ---- Node Setup
PAGES.ns = async function (page) {
  const via = connsOf(["scvmm", "hv"]); if (!via.length) { page.replaceChildren(h("p", {}, t("w.nodata"))); return; }
  const srv = h("select", { id: "ns-srv" }, via.map(c => h("option", { value: c.name }, `${c.name} (${t("w.type." + c.type)})`)));
  const host = h("input", { id: "ns-host", size: 36 }), scv = h("input", { id: "ns-scvmm", size: 36, value: (via.find(c => c.type === "scvmm") || {}).name || "" }), src = h("input", { id: "ns-src", size: 50, value: SESS.ns_source || "" }), feat = h("input", { id: "ns-feat", size: 60, value: SESS.ns_features || "" });
  const steps = [["hv_install", "ns.c.hv", true], ["fw_logging", "ns.c.fwlog", false], ["fw_scvmm", "ns.c.fwscvmm", false], ["copy", "ns.c.copy", false], ["cwa", "ns.c.cwa", false], ["networker", "ns.c.nw", false], ["hosts", "ns.c.hosts", false], ["restart", "w.ns.opt.restart", false]]
    .map(([k, lbl, on]) => ({ k, lbl, el: h("input", { type: "checkbox", checked: on }) }));
  const log = h("pre", { class: "log" }), state = h("p"); let busy = false;
  const start = async () => {
    if (busy) return; if (!host.value.trim()) { alert(t("w.ns.needhost")); return; }
    if (!steps.some(s => s.el.checked)) { alert(t("w.ns.nostep")); return; }
    const c = needChange("ns-chg"); if (!c) return; if (!confirm(t("w.ns.confirm", { h: host.value.trim() }))) return;
    const opts = { features: feat.value }; steps.forEach(s => { opts[s.k] = s.el.checked; });
    busy = true; log.textContent = ""; state.replaceChildren(h("span", { class: "muted" }, t("w.working")));
    try {
      const d = await POST("/api/nodesetup", { vc: srv.value, host: host.value.trim(), scvmm: scv.value.trim(), source: src.value.trim(), options: opts, change: c });
      let from = 0;
      for (;;) {
        const j = await GET("/api/jobs?" + qs({ id: d.job, from }));
        if (j.lines.length) { log.textContent += j.lines.join("\n") + "\n"; log.scrollTop = log.scrollHeight; } from = j.next;
        if (j.state !== "running") { state.replaceChildren(j.state === "done" ? h("span", { class: "ok" }, t("w.ns.finished")) : h("span", { class: "err" }, t("w.ns.finished.err", { msg: j.error }))); break; }
        await sleep(2000);
      }
    } catch (e) { state.replaceChildren(h("span", { class: "err" }, errText(e))); } finally { busy = false; }
  };
  page.replaceChildren(h("div", { class: "card" }, h("p", { class: "muted" }, t("w.ns.intro")),
    h("div", { class: "row" }, h("label", {}, t("w.ns.via"), srv), h("label", {}, t("ns.host"), host), h("label", {}, t("ns.scvmm"), scv)), h("div", { class: "row" }, h("label", {}, t("ns.source"), src)),
    h("h3", {}, t("ns.steps")), steps.map(s => h("div", {}, h("label", { class: "inline" }, s.el, t(s.lbl)))), h("div", { class: "row", style: "margin-top:8px" }, h("label", {}, t("ns.features"), feat)),
    h("div", { class: "row" }, changeField("ns-chg"), h("button", { class: "danger", disabled: !META.write, onclick: start }, t("w.ns.start")))),
    h("div", { class: "card" }, h("h3", {}, t("w.ns.log")), state, log));
};

// ---- Updates (Firmware / Treiber / OS) mit CVEs und CVSS-Score
const SEV_RANK = { none: 0, low: 1, medium: 2, high: 3, critical: 4 };
function sevBadge(sev, score, src) {
  const txt = score != null ? Number(score).toFixed(1) + " " + t("w.upd.sev." + sev) : (src === "vendor" ? t("w.upd.sev." + sev) + " *" : t("w.upd.sev.none"));
  return h("span", { class: "sev sev-" + sev, title: src === "vendor" ? t("w.upd.vendor") : "" }, txt);
}
PAGES.upd = async function (page, node) {
  const cats = node && node.category ? [node.category] : ["firmware", "driver", "os"];
  const st = await GET("/api/updates/status");
  let data = st.last || null;
  const vms = h("input", { type: "checkbox", id: "upd-vms", checked: store("upd_vms") === "1" });
  vms.addEventListener("change", () => store("upd_vms", vms.checked ? "1" : "0"));
  const q = h("input", { size: 24, placeholder: t("w.upd.filter") });
  const minSev = h("select", {}, ["none", "low", "medium", "high", "critical"].map(s => h("option", { value: s }, s === "none" ? t("w.upd.all") : t("w.upd.min") + " " + t("w.upd.sev." + s))));
  const info = h("div"), out = h("div"), prog = h("pre", { class: "help small" }); prog.hidden = true;
  const btn = h("button", { class: "primary", onclick: () => scan().catch(e => info.replaceChildren(h("p", { class: "err" }, errText(e)))) }, t("w.upd.scan"));
  async function follow(job) {
    btn.disabled = true; prog.hidden = false; let from = 0;
    try {
      for (;;) {
        const j = await GET("/api/jobs?" + qs({ id: job, from }));
        if (j.lines.length) { prog.textContent += (prog.textContent ? "\n" : "") + j.lines.join("\n"); from = j.next; }
        if (j.state !== "running") { if (j.state !== "done") throw new Error(j.error || "failed"); break; }
        await sleep(1500);
      }
      data = await GET("/api/updates/result?id=" + job);
    } finally { btn.disabled = false; prog.hidden = true; prog.textContent = ""; }
    draw();
  }
  async function scan() {
    info.replaceChildren(); prog.textContent = "";
    const d = await POST("/api/updates/scan", { include_vms: vms.checked });
    await follow(d.job);
  }
  const match = (it) => {
    if (SEV_RANK[it.sev] < SEV_RANK[minSev.value]) return false;
    const f = q.value.trim().toLowerCase(); if (!f) return true;
    return [it.system, it.cluster, it.platform, it.title, it.id, it.source, ...it.cves.map(c => c.id)].join(" ").toLowerCase().includes(f);
  };
  function cveCell(it) {
    if (!it.cves.length) return h("span", { class: "muted" }, "-");
    const a = it.cves.slice(0, 4).map(c => h("a", { class: "sev sev-" + c.sev, href: "https://nvd.nist.gov/vuln/detail/" + encodeURIComponent(c.id), target: "_blank", rel: "noopener noreferrer", title: c.score == null ? t("w.upd.noscore") : "CVSS " + c.score },
      c.id + (c.score != null ? " · " + Number(c.score).toFixed(1) : " · ?")));
    if (it.cves.length > 4) a.push(h("span", { class: "muted", title: it.cves.slice(4).map(c => c.id).join(", ") }, " +" + (it.cves.length - 4)));
    return h("span", { class: "cves" }, a);
  }
  function draw() {
    info.replaceChildren(); out.replaceChildren();
    if (!data) { out.append(h("div", { class: "card" }, h("p", { class: "muted" }, t("w.upd.none")))); return; }
    const bits = [t("w.upd.asof", { ts: new Date(data.ts * 1000).toLocaleString(LANG), s: data.seconds })];
    if (data.skipped) bits.push(t("w.upd.skipped", { n: data.skipped }));
    info.append(h("p", { class: "muted" }, bits.join(" · ")));
    if (!st.nvd) info.append(h("p", { class: "warn" }, t("w.upd.nonvd")));
    else if (data.nvd_error) info.append(h("p", { class: "warn" }, t("w.upd.nvderr", { m: data.nvd_error })));
    else if (data.cve_total) info.append(h("p", { class: "muted" }, t("w.upd.cvestat", { a: data.cve_scored, b: data.cve_total })));
    if (data.ome === "not_configured" && cats.includes("firmware")) info.append(h("p", { class: "warn" }, t("w.upd.noome")));
    if (data.ome_unmatched && data.ome_unmatched.length) info.append(h("p", { class: "muted" }, t("w.upd.unmatched", { n: data.ome_unmatched.length }) + ": " + data.ome_unmatched.slice(0, 8).join(", ")));
    if (data.failed && data.failed.length) info.append(h("p", { class: "warn", title: data.failed.join(", ") }, t("w.upd.failed", { n: data.failed.length }) + ": " + data.failed.slice(0, 6).join(", ") + (data.failed.length > 6 ? " ..." : "")));
    if (errList(data.errors)) info.append(errList(data.errors));
    for (const c of cats) {
      const all = data.items.filter(i => i.category === c), rows = all.filter(match), s = data.summary[c] || {};
      const chips = ["critical", "high", "medium", "low", "none"].filter(k => s[k]).map(k => h("span", { class: "sev sev-" + k }, t("w.upd.sev." + k) + ": " + s[k]));
      const dl = h("button", { onclick: () => csvDownload("updates-" + c + ".csv", ["System", "Typ", "Plattform", "Cluster", "Update", "ID", "Installiert", "Verfuegbar", "Neustart", "Score", "Stufe", "CVEs"],
        rows.map(r => [r.system, r.sys_kind, r.platform, r.cluster, r.title, r.id, r.installed, r.available, r.reboot ? "ja" : "", r.score ?? "", r.sev, r.cves.map(x => x.id).join(" ")])) }, t("w.upd.csv"));
      out.append(h("div", { class: "card" }, h("div", { class: "row" }, h("h3", { class: "inl" }, t("w.upd.cat." + c) + " (" + rows.length + (rows.length !== all.length ? "/" + all.length : "") + ")"),
        h("span", { class: "muted" }, t("w.upd.systems", { n: s.systems || 0 })), chips, dl),
        rows.length ? h("div", { class: "upd" }, mkTable([
          { h: t("w.upd.col.system"), f: r => h("span", {}, r.system, " ", r.sys_kind === "vm" ? h("span", { class: "tag" }, "VM") : "") },
          { h: t("w.upd.col.cluster"), f: r => h("span", { title: r.platform }, r.cluster || "-", h("br"), h("span", { class: "muted small" }, r.platform)) },
          { h: t("w.upd.col.update"), f: r => h("span", { title: r.source }, r.title, r.id && !r.title.includes(r.id) ? " (" + r.id + ")" : "") },
          { h: t("w.upd.col.version"), f: r => r.available ? (r.installed || "?") + " → " + r.available : r.installed },
          { h: t("w.upd.col.reboot"), f: r => r.reboot ? t("w.yes") : "" },
          { h: t("w.upd.col.score"), f: r => sevBadge(r.sev, r.score, r.sev_src), v: r => String(r.score != null ? r.score : Math.max(0, SEV_RANK[r.sev] * 2 - 1)) },
          { h: "CVE", f: cveCell }], rows))
          : h("p", { class: "ok" }, all.length ? t("w.upd.nomatch") : t("w.upd.uptodate"))));
    }
    out.append(h("p", { class: "muted small" }, t("w.upd.legend")));
  }
  q.addEventListener("input", draw); minSev.addEventListener("change", draw);
  page.replaceChildren(h("div", { class: "card" }, h("div", { class: "row" }, btn, h("label", { class: "inline" }, vms, " ", t("w.upd.vms")), h("label", {}, t("lbl.search"), q), h("label", {}, t("w.upd.sevfilter"), minSev)), prog), info, out);
  draw();
  if (st.running && st.job) follow(st.job).catch(e => info.replaceChildren(h("p", { class: "err" }, errText(e))));
};

// ---- ClusterUpdate (rollierendes Host-Update)
PAGES.hu = async function (page) {
  const d = await GET("/api/hostupdate/clusters");
  if (!d.clusters.length) { page.replaceChildren(h("div", { class: "card" }, h("p", { class: "warn" }, t("w.hu.none")))); return; }
  const sel = h("select", { id: "hu-cl" }, d.clusters.map((c, i) => h("option", { value: i }, c.cluster + " (" + c.vc + ")")));
  const dummy = h("input", { id: "hu-dummy", size: 22, value: store("hu_dummy") || "", placeholder: "dummy-ping01" });
  const ping = h("input", { id: "hu-ping", size: 22, value: store("hu_ping") || "", placeholder: t("w.hu.ping.ph") });
  const wait = h("input", { id: "hu-wait", type: "number", min: 1, max: 240, value: d.defaults.wait_min, style: "width:70px" });
  const dry = h("input", { id: "hu-dry", type: "checkbox", checked: true });
  const hostBox = h("div", { class: "hostlist" }), log = h("pre", { class: "log" }), state = h("p");
  let order = [], on = new Set(), job = null;
  function cur() { return d.clusters[+sel.value]; }
  function drawHosts() {
    hostBox.replaceChildren(...order.map((n, i) => h("div", { class: "hrow" },
      h("input", { type: "checkbox", checked: on.has(n), onclick: e => { e.target.checked ? on.add(n) : on.delete(n); } }), " ", h("span", {}, (i + 1) + ". " + n), " ",
      h("button", { class: "mini", title: "↑", onclick: () => { if (i) { [order[i - 1], order[i]] = [order[i], order[i - 1]]; drawHosts(); } } }, "↑"),
      h("button", { class: "mini", title: "↓", onclick: () => { if (i < order.length - 1) { [order[i + 1], order[i]] = [order[i], order[i + 1]]; drawHosts(); } } }, "↓"))));
  }
  function pick() { order = cur().nodes.slice(); on = new Set(order.slice(0, Math.max(1, order.length - 1))); drawHosts(); }
  sel.addEventListener("change", pick); pick();
  const startBtn = h("button", { class: "primary", onclick: () => start().catch(e => state.replaceChildren(h("span", { class: "err" }, errText(e)))) }, t("w.hu.start"));
  const cancelBtn = h("button", { onclick: () => POST("/api/hostupdate/cancel", { job }).then(() => state.replaceChildren(h("span", { class: "warn" }, t("w.hu.cancelreq")))).catch(e => state.replaceChildren(h("span", { class: "err" }, errText(e)))) }, t("w.hu.cancel"));
  cancelBtn.hidden = true;
  async function start() {
    const c = cur(), hosts = order.filter(n => on.has(n));
    if (!hosts.length) { alert(t("w.hu.nohost")); return; }
    if (!dummy.value.trim()) { alert(t("w.hu.nodummy")); return; }
    store("hu_dummy", dummy.value); store("hu_ping", ping.value);
    let change = "";
    if (!dry.checked) { change = needChange("hu-chg"); if (!change) return; if (!confirm(t("w.hu.confirm", { n: hosts.length, c: c.cluster, m: wait.value }))) return; }
    log.textContent = ""; state.replaceChildren();
    const r = await POST("/api/hostupdate", { vc: c.vc, cluster: c.cluster, hosts, dummy_vm: dummy.value.trim(), dummy_ping: ping.value.trim(), wait_min: +wait.value, dry_run: dry.checked, change });
    job = r.job; startBtn.disabled = true; cancelBtn.hidden = dry.checked; let from = 0;
    try {
      for (;;) {
        const j = await GET("/api/jobs?" + qs({ id: job, from }));
        if (j.lines.length) { log.textContent += j.lines.join("\n") + "\n"; log.scrollTop = log.scrollHeight; } from = j.next;
        if (j.state !== "running") { state.replaceChildren(h("span", { class: j.state === "done" ? "ok" : "err" }, j.state === "done" ? t(dry.checked ? "w.hu.drydone" : "w.hu.done") : t("w.hu.failed"))); break; }
        await sleep(2000);
      }
    } finally { startBtn.disabled = false; cancelBtn.hidden = true; }
  }
  page.replaceChildren(
    h("div", { class: "card" }, h("p", { class: "muted" }, t("w.hu.intro")),
      h("div", { class: "row" }, h("label", {}, t("w.hu.cluster"), sel), h("label", {}, t("w.hu.dummy"), dummy), h("label", {}, t("w.hu.ping"), ping), h("label", {}, t("w.hu.wait"), wait)),
      h("label", {}, t("w.hu.hosts")), hostBox,
      h("div", { class: "row" }, h("label", { class: "inline" }, dry, " ", t("w.hu.dry")), changeField("hu-chg"), startBtn, cancelBtn), state),
    h("div", { class: "card" }, log));
};

// ---- Hilfe
PAGES.help = async function (page) {
  const docs = ["main", "cap", "deploy", "resize", "roles", "affinity", "netbox", "nodesetup", "updates", "hostupdate", "readme", "security", "legal", "changelog"];
  const body = h("pre", { class: "help" }), nav = h("div", { class: "helpnav" });
  async function show(doc) {
    nav.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.doc === doc));
    try { const d = await GET("/api/help?" + qs({ doc, lang: LANG })); body.textContent = d.text; } catch (e) { body.textContent = errText(e); }
  }
  docs.forEach(d => nav.append(h("button", { "data-doc": d, onclick: () => show(d) }, t("w.help." + d))));
  page.replaceChildren(h("div", { class: "card" }, nav, body)); await show("main");
};

// ---------------------------------------------------------------- Start
async function boot() {
  try { I18N = await (await fetch("i18n.json?v=" + Date.now())).json(); } catch (e) { I18N = {}; }
  const nav = (navigator.language || "de").slice(0, 2); LANG = store("lang") || (["de", "en", "fr", "pt"].includes(nav) ? nav : "en");
  $("#lang").addEventListener("change", e => setLang(e.target.value));
  $("#btn-logout").addEventListener("click", async () => { try { await POST("/api/logout"); } catch (e) { /* egal */ } SESS = null; showLogin(""); });
  $("#login-form").addEventListener("submit", async ev => {
    ev.preventDefault(); const err = $("#lg-err"), st = $("#lg-status"); err.textContent = ""; st.replaceChildren();
    try { await POST("/api/login", { username: $("#lg-user").value.trim(), password: $("#lg-pass").value }); $("#lg-pass").value = ""; await enter(); }
    catch (e) {
      err.textContent = errText(e);
      if (e.data && e.data.status) st.replaceChildren(h("ul", { class: "msgs" }, e.data.status.map(s => h("li", {}, `${s.name}: ${s.error}`))));
    }
  });
  META = await GET("/api/meta"); setLang(LANG);
  try { SESS = await GET("/api/session"); await enter(); } catch (e) { showLogin(""); }
}
boot();
})();
