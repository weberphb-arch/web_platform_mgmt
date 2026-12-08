(function () {
  "use strict";
  var JS_VERSION = "1.4.3";
  var $ = function (id) { return document.getElementById(id); };
  var D = { ov: null, opts: null, busy: false };
  var S = { lang: "de", tab: "conn", meta: null, sess: null, cap: null, vms: [], vm: null, roles: null, sort: {}, logs: [], selRow: null, selRole: null };

  /* ---------- Sprache ---------- */
  try { S.lang = localStorage.getItem("tb_lang") || ""; } catch (e) { S.lang = ""; }
  if (!window.I18N.langs.includes(S.lang)) {
    var nl = (navigator.language || "de").slice(0, 2).toLowerCase();
    S.lang = window.I18N.langs.includes(nl) ? nl : "de";
  }
  function t(key, args) { return window.I18N.t(S.lang, key, args); }
  function esc(s) { return String(s === null || s === undefined ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function num(v) { return v === null || v === undefined ? "" : v; }

  function applyStatic() {
    document.documentElement.lang = S.lang;
    document.querySelectorAll("[data-i]").forEach(function (e) { e.textContent = t(e.getAttribute("data-i")); });
    document.querySelectorAll(".langsel").forEach(function (sel) {
      sel.innerHTML = window.I18N.langs.map(function (l) { return '<option value="' + l + '">' + window.I18N.names[l] + "</option>"; }).join("");
      sel.value = S.lang;
    });
    $("helpBtn").title = t("help_here");
    renderTshirts();
    renderDemo();
    renderStale();
    renderSessInfo();
    if (S.sess) { renderConn(); renderCap(); renderVms(); renderVmSel(); renderRoles(); renderRoleDetail(); dpRender(); $("roNote").textContent = t(S.sess.write ? "ro_changes_note" : "ro_readonly_mode"); }
    renderLog();
    var le = $("loginErr");
    if (le.dataset.key && window.I18N.has(le.dataset.key)) le.textContent = t(le.dataset.key);
    renderLoginStatus();
  }
  function setLang(l) {
    S.lang = l;
    try { localStorage.setItem("tb_lang", l); } catch (e) { /* ignore */ }
    applyStatic();
  }
  document.querySelectorAll(".langsel").forEach(function (sel) { sel.addEventListener("change", function () { setLang(sel.value); }); });

  /* ---------- Log ---------- */
  function log(key, args) {
    var d = new Date();
    var p = function (n) { return (n < 10 ? "0" : "") + n; };
    S.logs.push({ ts: p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()), key: key, args: args || {} });
    if (S.logs.length > 500) S.logs.shift();
    renderLog();
  }
  function logText() { return S.logs.map(function (e) { return "[" + e.ts + "] " + (e.raw !== undefined ? e.raw : t(e.key, e.args)); }).join("\n"); }
  function renderLog() { var l = $("log"); l.value = logText(); l.scrollTop = l.scrollHeight; }
  function logRaw(text) { S.logs.push({ ts: new Date().toTimeString().slice(0, 8), raw: text }); renderLog(); }
  function toast(msg) { var e = $("toast"); e.textContent = msg; e.classList.remove("hidden"); setTimeout(function () { e.classList.add("hidden"); }, 2000); }
  function copy(text) {
    var done = function () { toast(t("copied")); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done, fallback); } else fallback();
    function fallback() {
      var ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { /* ignore */ }
      document.body.removeChild(ta);
    }
  }
  $("lgSel").onclick = function () {
    var l = $("log"); var s = l.value.substring(l.selectionStart, l.selectionEnd);
    copy(s || l.value);
  };
  $("lgAll").onclick = function () { copy($("log").value); };
  $("lgClear").onclick = function () { S.logs = []; renderLog(); };
  $("lgSave").onclick = function () { download("toolbox-log.txt", $("log").value, "text/plain"); };
  function download(name, text, type) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + text], { type: type + ";charset=utf-8" }));
    a.download = name; document.body.appendChild(a); a.click(); document.body.removeChild(a);
  }

  /* ---------- API ---------- */
  function api(method, url, body) {
    var o = { method: method, headers: { "X-Requested-With": "toolbox" }, credentials: "same-origin" };
    if (body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(body); }
    return fetch(url, o).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) {
          if (r.status === 401 && j.error === "not_logged_in") { toLogin("session_expired"); }
          var e = new Error(j.error || "error"); e.data = j; e.status = r.status; throw e;
        }
        return j;
      });
    });
  }
  function errText(e) {
    var k = "err_" + (e.data && e.data.error || "");
    if (window.I18N.has(k)) return t(k, e.data);
    return t("err_generic") + ": " + ((e.data && (e.data.message || e.data.error)) || e.message);
  }
  function fail(e) { logRaw(t("lg_error", { msg: errText(e) })); }
  function q(o) { return Object.keys(o).map(function (k) { return k + "=" + encodeURIComponent(o[k]); }).join("&"); }

  /* ---------- Ansichten ---------- */
  function show(view) { $("loginView").classList.toggle("hidden", view !== "login"); $("appView").classList.toggle("hidden", view !== "app"); }
  function renderStale() {
    var b = $("stale");
    if (S.meta && S.meta.version !== JS_VERSION) { b.textContent = t("ui_stale", { js: JS_VERSION, srv: S.meta.version }); b.classList.remove("hidden"); } else b.classList.add("hidden");
  }
  function renderDemo() {
    var d = $("demo");
    if (S.meta && S.meta.demo) { d.textContent = t("demo_banner"); d.classList.remove("hidden"); } else d.classList.add("hidden");
  }
  function renderSessInfo() {
    var m = S.sess ? S.sess.timeout_min : (S.meta && S.meta.timeout_min);
    $("sessinfo").textContent = m ? t("session_info", { min: m }) : "";
  }
  function toLogin(msgKey) {
    S.sess = null; S.cap = null; S.vms = []; S.vm = null; S.roles = null; D.ov = null; D.opts = null;
    show("login");
    var e = $("loginErr");
    if (msgKey) { e.textContent = t(msgKey); e.classList.remove("hidden"); e.dataset.key = msgKey; } else { e.classList.add("hidden"); delete e.dataset.key; }
    $("loginStatus").innerHTML = "";
  }
  function loadSession() {
    return api("GET", "/api/session").then(function (s) {
      S.sess = s;
      document.body.classList.toggle("ro", !s.write);
      show("app");
      $("who").textContent = s.user;
      applyStatic();
      switchTab(S.tab);
    });
  }

  /* ---------- Tabs / Hilfe ---------- */
  function switchTab(tab) {
    S.tab = tab;
    document.querySelectorAll("#tabs button").forEach(function (b) { b.classList.toggle("active", b.dataset.tab === tab); });
    ["conn", "cap", "deploy", "resize", "roles"].forEach(function (n) { $("p_" + n).classList.toggle("hidden", n !== tab); });
    if (tab === "cap" && !S.cap) loadCap(false);
    if (tab === "roles" && !S.roles) loadRoles(false);
    if (tab === "deploy" && !D.ov) dpLoadOverview();
  }
  document.querySelectorAll("#tabs button").forEach(function (b) { b.onclick = function () { switchTab(b.dataset.tab); }; });

  var HELPDOC = { conn: "main", cap: "cap", deploy: "deploy", resize: "resize", roles: "roles" };
  function openHelp(doc) {
    if (doc === "current") doc = S.sess ? HELPDOC[S.tab] : "readme";
    $("helpMenu").classList.add("hidden");
    $("helpTitle").textContent = t("help_title") + " - " + t("help_" + doc);
    $("helpText").textContent = t("loading");
    $("helpDlg").classList.remove("hidden");
    api("GET", "/api/help?" + q({ doc: doc, lang: S.lang })).then(function (r) { $("helpText").textContent = r.text; },
      function (e) { $("helpText").textContent = errText(e); });
  }
  $("helpBtn").onclick = function (ev) { ev.stopPropagation(); $("helpMenu").classList.toggle("hidden"); };
  document.querySelectorAll("#helpMenu button").forEach(function (b) { b.onclick = function () { openHelp(b.dataset.help); }; });
  $("helpClose").onclick = function () { $("helpDlg").classList.add("hidden"); };
  $("loginHelp").onclick = function () { openHelp("readme"); };
  document.addEventListener("click", function () { $("helpMenu").classList.add("hidden"); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "F1") { ev.preventDefault(); openHelp("current"); }
    if (ev.key === "Escape") { $("helpDlg").classList.add("hidden"); $("ratioDlg").classList.add("hidden"); }
  });

  /* ---------- Generische sortierbare Tabelle ---------- */
  function table(box, id, cols, rows, opt) {
    opt = opt || {};
    var st = S.sort[id];
    var data = rows.slice();
    if (st) {
      var c = cols.filter(function (x) { return x.key === st.key; })[0];
      var val = function (r) { var v = c && c.sort ? c.sort(r) : r[st.key]; return v === null || v === undefined ? "" : v; };
      data.sort(function (a, b) {
        var x = val(a), y = val(b), r;
        if (typeof x === "number" && typeof y === "number") r = x - y; else r = String(x).localeCompare(String(y), S.lang, { numeric: true });
        return st.dir === "asc" ? r : -r;
      });
    }
    var h = '<div class="tablewrap"><table><thead><tr>' + cols.map(function (c) {
      var cl = (c.num ? "n " : "") + (st && st.key === c.key ? "sorted-" + st.dir : "");
      return '<th data-k="' + c.key + '" class="' + cl + '">' + esc(t(c.label)) + "</th>";
    }).join("") + "</tr></thead><tbody>" + data.map(function (r, i) {
      var rc = opt.rowClass ? opt.rowClass(r) : "";
      if (opt.selected && opt.selected(r)) rc += " sel";
      return '<tr data-i="' + i + '" class="' + rc + '">' + cols.map(function (c) {
        var txt = c.fmt ? c.fmt(r) : num(r[c.key]);
        var cc = (c.num ? "n " : "") + (c.cls ? c.cls(r) : "");
        return '<td class="' + cc + '">' + (c.html ? txt : esc(txt)) + "</td>";
      }).join("") + "</tr>";
    }).join("") + "</tbody></table></div>";
    box.innerHTML = h;
    box.querySelectorAll("th").forEach(function (th) {
      th.onclick = function () {
        var k = th.dataset.k, cur = S.sort[id];
        S.sort[id] = { key: k, dir: cur && cur.key === k && cur.dir === "asc" ? "desc" : (cur && cur.key === k ? "asc" : "asc") };
        if (cur && cur.key === k && cur.dir === "asc") S.sort[id].dir = "desc"; else S.sort[id].dir = "asc";
        if (opt.redraw) opt.redraw();
      };
    });
    if (opt.onRow) box.querySelectorAll("tbody tr").forEach(function (tr) { tr.onclick = function () { opt.onRow(data[+tr.dataset.i]); }; });
    return data;
  }

  /* ---------- Verbindungen ---------- */
  function renderConn() {
    var rows = S.sess.vcenters;
    table($("connTable"), "conn", [
      { key: "name", label: "c_name" },
      { key: "status", label: "c_status", html: true, fmt: function (r) { var ok = r.status === "connected"; return '<span class="dot ' + (ok ? "g" : "r") + '"></span>' + esc(t(ok ? "st_connected" : "st_failed")); } },
      { key: "version", label: "c_version" },
      { key: "build", label: "c_build" },
      { key: "error", label: "c_error" }
    ], rows, { redraw: renderConn });
  }

  /* ---------- Groessen ---------- */
  function renderTshirts() {
    var ts = (S.sess && S.sess.tshirts) || [];
    ["cTs", "rTs"].forEach(function (id) {
      var sel = $(id), old = sel.value;
      sel.innerHTML = '<option value="">' + esc(t("cap_custom")) + "</option>" + ts.map(function (x, i) {
        return '<option value="' + i + '">' + esc(x.name + " (" + x.vcpu + " / " + x.ram_gb + " GB)") + "</option>";
      }).join("");
      sel.value = old;
    });
  }
  function bindTs(selId, cpuId, ramId, after) {
    $(selId).onchange = function () {
      var v = $(selId).value; if (v === "") return;
      var x = S.sess.tshirts[+v]; $(cpuId).value = x.vcpu; $(ramId).value = x.ram_gb; after();
    };
  }
  function sizeText(sz) {
    if (!sz) return "";
    var txt = t(sz.code, sz.args);
    var v = sz.vram;
    if (v && v.code && sz.code !== "size_tshirt") txt += " | " + t(v.code, v.args);
    else if (v && v.code) txt += " | " + t(v.code, v.args);
    return txt;
  }

  /* ---------- Platzierungsregeln (Spiegel der Server-Logik in core.py) ---------- */
  var WANT = { windows: "WIN", linux: "UNIX", vdi: "VDI" };
  function hasTok(name, tok) { return new RegExp("(^|[^A-Z])" + tok + "($|[^A-Z])").test(String(name).toUpperCase()); }
  function clusterKind(name) { return ["WIN", "UNIX", "VDI", "HANA"].filter(function (k) { return hasTok(name, k); })[0] || ""; }
  function placeOf(name, wl) {
    var want = WANT[wl], kind = clusterKind(name);
    if (!want) return "possible";
    return kind === want ? "preferred" : (kind ? "avoid" : "possible");
  }
  function guessWl(tpl) {
    var n = String(tpl).toLowerCase();
    if (/vdi|horizon|desktop/.test(n)) return "vdi";
    if (/win|w2k|server20/.test(n)) return "windows";
    if (/linux|rhel|redhat|centos|rocky|alma|ubuntu|debian|sles|suse|oel|oracle/.test(n)) return "linux";
    return "other";
  }
  var placeCls = { preferred: "ok", possible: "", avoid: "warn" };

  /* ---------- Kapazitaet ---------- */
  function capParams(refresh) {
    return { wl: $("cWl").value, ht: $("cHt").checked ? 1 : 0, off: $("cOff").checked ? 1 : 0, oc: $("cOc").value || 1, cpu: $("cCpu").value || 4, ram: $("cRam").value || 16, count: $("cCount").value || 1, refresh: refresh ? 1 : 0 };
  }
  function loadCap(refresh) {
    var t0 = Date.now();
    log("lg_read_cap", { v: S.sess.vcenters.filter(function (v) { return v.status === "connected"; }).length });
    api("GET", "/api/capacity?" + q(capParams(refresh))).then(function (r) {
      S.cap = r;
      (r.errors || []).forEach(function (e) { log("lg_vc_failed", { vc: e.vcenter, msg: e.error }); });
      renderCap();
      log("lg_done", { sec: ((Date.now() - t0) / 1000).toFixed(1) });
    }, fail);
  }
  var fitsCls = { yes: "ok", limited: "warn", no: "bad" };
  var capCols = [
    { key: "vcenter", label: "c_vcenter" }, { key: "cluster", label: "c_cluster" }, { key: "typ", label: "c_typ" },
    { key: "kind", label: "c_kind", fmt: function (r) { return (r.kind || "-") + (r.mirror ? " MIR" + (r.rz && r.rz.length ? " (" + r.rz.join("/") + ")" : " (?)") : ""); },
      cls: function (r) { return r.rz_missing ? "warn" : ""; } },
    { key: "site", label: "c_site" },
    { key: "place", label: "c_place", fmt: function (r) { return t("place_" + r.place); }, cls: function (r) { return placeCls[r.place]; } },
    { key: "ratio", label: "c_ratio", num: true, fmt: function (r) { return r.ratio; } },
    { key: "ratio_now", label: "c_ratio_now", num: true, fmt: function (r) { return r.ratio_now === null || r.ratio_now === undefined ? "" : String(r.ratio_now).replace("n/a", "-"); } },
    { key: "hosts", label: "c_hosts", num: true }, { key: "hosts_active", label: "c_hosts_active", num: true },
    { key: "pcpu_total", label: "c_pcpu_total", num: true }, { key: "pcpu_n1", label: "c_pcpu_n1", num: true },
    { key: "vcpu_max", label: "c_vcpu_max", num: true }, { key: "vcpu_used", label: "c_vcpu_used", num: true }, { key: "vcpu_free", label: "c_vcpu_free", num: true },
    { key: "ram_total", label: "c_ram_total", num: true }, { key: "ram_n1", label: "c_ram_n1", num: true }, { key: "ram_used", label: "c_ram_used", num: true }, { key: "ram_free", label: "c_ram_free", num: true },
    { key: "vms", label: "c_vms", num: true }, { key: "max_vms", label: "c_max_vms", num: true },
    { key: "hosts_ram_ok", label: "c_hosts_ram_ok", num: true },
    { key: "fits", label: "c_fits", fmt: function (r) { return t("fits_" + r.fits); }, cls: function (r) { return fitsCls[r.fits]; } }
  ];
  function renderCap() {
    if (!S.cap) return;
    var sz = S.cap.size, box = $("cSize");
    if (sz) { box.textContent = sizeText(sz); box.className = "note " + (sz.level === "ok" ? "ok" : sz.level === "bad" ? "bad" : ""); } else box.classList.add("hidden");
    var rb = $("cReco"), rec = S.cap.recommend || [];
    if (S.cap.wl && S.cap.wl !== "other") {
      rb.textContent = rec.length ? t("cap_reco", { list: rec.map(function (x) { return x.vcenter + "/" + x.cluster; }).join(", ") }) : t("cap_reco_none");
      rb.className = "note " + (rec.length ? "ok" : "bad");
    } else rb.className = "note hidden";
    if (S.cap.rows.some(function (r) { return r.rz_missing; })) $("cInfo").dataset.mir = "1"; else delete $("cInfo").dataset.mir;
    var vcs = {}; S.cap.rows.forEach(function (r) { vcs[r.vcenter] = 1; });
    $("cInfo").textContent = t("cap_loaded", { n: S.cap.rows.length, v: Object.keys(vcs).length });
    table($("cTable"), "cap", capCols, S.cap.rows, {
      rowClass: function (r) { return fitsCls[r.fits]; },
      selected: function (r) { return S.selRow && S.selRow.vcenter === r.vcenter && S.selRow.cluster === r.cluster; },
      onRow: function (r) { S.selRow = r; $("cSetRatio").disabled = false; $("cResetRatio").disabled = false; $("cToDeploy").disabled = false; renderCap(); },
      redraw: renderCap
    });
  }
  ["cHt", "cOff", "cOc", "cCpu", "cRam", "cCount", "cWl"].forEach(function (id) {
    $(id).addEventListener("change", function () { if (id === "cCpu" || id === "cRam") $("cTs").value = ""; loadCapSoon(); });
  });
  var capTimer = null;
  function loadCapSoon() { clearTimeout(capTimer); capTimer = setTimeout(function () { loadCap(false); }, 300); }
  bindTs("cTs", "cCpu", "cRam", loadCapSoon);
  $("cRefresh").onclick = function () { loadCap(true); };
  $("cCsv").onclick = function () {
    if (!S.cap) return;
    var rows = S.cap.rows, keys = capCols.map(function (c) { return c.key; });
    var csv = [capCols.map(function (c) { return t(c.label); }).join(";")].concat(rows.map(function (r) {
      return capCols.map(function (c) { var v = c.fmt ? c.fmt(r) : num(r[c.key]); return '"' + String(v).replace(/"/g, '""') + '"'; }).join(";");
    })).join("\r\n");
    void keys;
    download("capacity.csv", csv, "text/csv");
  };
  $("cSetRatio").onclick = function () {
    if (!S.selRow) return;
    $("ratioPrompt").textContent = t("cap_ratio_prompt", { cluster: S.selRow.cluster, vc: S.selRow.vcenter });
    $("ratioVal").value = String(Math.max(1, Math.round(parseFloat(String(S.selRow.ratio).replace("1:", ""))) || 1)); $("ratioDlg").classList.remove("hidden"); $("ratioVal").focus();
  };
  $("ratioCancel").onclick = function () { $("ratioDlg").classList.add("hidden"); };
  $("ratioForm").onsubmit = function (ev) {
    ev.preventDefault();
    var v = parseInt($("ratioVal").value, 10), r = S.selRow;
    if (!(v >= 1 && v <= 50) || String(v) !== $("ratioVal").value.trim()) { fail({ data: { error: "bad_ratio" } }); return; }
    $("ratioDlg").classList.add("hidden");
    api("POST", "/api/ratio", { vc: r.vcenter, cluster: r.cluster, ratio: v }).then(function () { log("lg_ratio_set", { cluster: r.cluster, n: v }); loadCap(false); }, fail);
  };
  $("cResetRatio").onclick = function () {
    var r = S.selRow; if (!r) return;
    api("POST", "/api/ratio", { vc: r.vcenter, cluster: r.cluster, ratio: null }).then(function () { log("lg_ratio_reset", { cluster: r.cluster }); loadCap(false); }, fail);
  };

  /* ---------- VM-Anpassung ---------- */
  var vmCols = [
    { key: "name", label: "c_vm" }, { key: "vc", label: "c_vcenter" }, { key: "cluster", label: "c_cluster" },
    { key: "cpu", label: "cap_vcpu", num: true }, { key: "ram_gb", label: "cap_ram", num: true },
    { key: "power", label: "c_state", fmt: function (r) { return t("po_" + r.power); } }
  ];
  function searchVms() {
    var s = $("rSearch").value.trim();
    if (s.length < 2) { $("rInfo").textContent = t("err_query_too_short"); return; }
    log("lg_search_vm", { q: s });
    api("GET", "/api/vms?" + q({ q: s })).then(function (r) {
      S.vms = r.vms; S.vm = null; $("rResult").innerHTML = "";
      (r.errors || []).forEach(function (e) { log("lg_vc_failed", { vc: e.vcenter, msg: e.error }); });
      renderVms(); renderVmSel();
    }, fail);
  }
  function renderVms() {
    $("rInfo").textContent = S.vms.length ? t("rz_hits", { n: S.vms.length }) : "";
    if (!S.vms.length) { $("rTable").innerHTML = ""; return; }
    table($("rTable"), "vms", vmCols, S.vms, {
      selected: function (r) { return S.vm && S.vm.id === r.id && S.vm.vc === r.vc; },
      onRow: function (r) { S.vm = r; $("rCpu").value = r.cpu; $("rRam").value = Math.round(r.ram_gb); $("rTs").value = ""; $("rResult").innerHTML = ""; renderVms(); renderVmSel(); },
      redraw: renderVms
    });
  }
  function renderVmSel() {
    var box = $("rSel");
    if (!S.vm) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    $("rCur").textContent = t("rz_current", { vm: S.vm.name, vc: S.vm.vc, cluster: S.vm.cluster || "-", cpu: S.vm.cpu, ram: Math.round(S.vm.ram_gb) });
  }
  $("rGo").onclick = searchVms;
  $("rSearch").addEventListener("keydown", function (ev) { if (ev.key === "Enter") searchVms(); });
  bindTs("rTs", "rCpu", "rRam", function () { /* nur Eingabe */ });
  $("rCpu").addEventListener("input", function () { $("rTs").value = ""; });
  $("rRam").addEventListener("input", function () { $("rTs").value = ""; });
  var lastCheck = null;
  $("rCheck").onclick = function () {
    if (!S.vm) { $("rInfo").textContent = t("rz_select_hint"); return; }
    var cpu = parseInt($("rCpu").value, 10), ram = parseInt($("rRam").value, 10), vm = S.vm;
    log("lg_check_vm", { vm: vm.name, cpu: cpu, ram: ram });
    api("POST", "/api/vm/check", { vc: vm.vc, vm_id: vm.id, cpu: cpu, ram: ram, ht: $("rHt").checked, off: $("rOff").checked, oc: parseFloat($("rOc").value) || 1 }).then(function (r) {
      lastCheck = r; lastCheck._req = { vc: vm.vc, vm_id: vm.id, cpu: cpu, ram: ram, ht: $("rHt").checked, off: $("rOff").checked, oc: parseFloat($("rOc").value) || 1 }; renderCheck();
      log("lg_check_done", { vm: vm.name, verdict: t(r.fits ? "rz_verdict_ok" : "rz_verdict_bad") });
    }, function (e) { lastCheck = null; $("rResult").innerHTML = '<div class="err">' + esc(errText(e)) + "</div>"; fail(e); });
  };
  function hintText(h) {
    var a = h.args || {};
    if (h.code === "size") return t("hint_size", { text: sizeText({ code: a.hint, args: {}, vram: a.vram }) });
    return t("hint_" + h.code, a);
  }
  function renderCheck() {
    var r = lastCheck, box = $("rResult");
    if (!r) { box.innerHTML = ""; renderApply(); return; }
    var c = r.cluster;
    var html = '<div class="verdict ' + (r.fits ? "ok" : "bad") + '">' + esc(t(r.fits ? "rz_verdict_ok" : "rz_verdict_bad")) + "</div>" +
      "<div>" + esc(t("rz_cluster_line", { name: c.name, typ: c.typ, ratio: c.ratio, act: c.hosts_active, hosts: c.hosts })) + "</div>";
    box.innerHTML = html + '<div id="rRows"></div>' + (r.hints.length ? "<h4>" + esc(t("hints_title")) + '</h4><ul class="hints">' + r.hints.map(function (h) { return "<li>" + esc(hintText(h)) + "</li>"; }).join("") + "</ul>" : "");
    var rc = { OK: "ok", CHECK: "warn", NOT_ENOUGH: "bad" };
    table($("rRows"), "rrows", [
      { key: "key", label: "r_check", fmt: function (x) { return t("row_" + x.key); }, sort: function (x) { return t("row_" + x.key); } },
      { key: "cur", label: "r_cur", num: true }, { key: "new", label: "r_new", num: true }, { key: "delta", label: "r_delta", num: true },
      { key: "free_before", label: "r_before", num: true }, { key: "free_after", label: "r_after", num: true },
      { key: "result", label: "r_result", fmt: function (x) { return t("res_" + x.result); }, cls: function (x) { return rc[x.result]; } }
    ], r.rows, { rowClass: function (x) { return rc[x.result]; }, redraw: renderCheck });
    renderApply();
  }
  function needsOffline(vm, q2) {
    var ram0 = Math.round(vm.ram_gb);
    return vm.power === "poweredOn" && ((q2.cpu !== vm.cpu && !vm.hotadd_cpu) || (q2.ram !== ram0 && !vm.hotadd_ram) || q2.cpu < vm.cpu || q2.ram < ram0);
  }
  function renderApply() {
    var r = lastCheck, box = $("rApply");
    if (!r || !r.fits || !r._req) { box.classList.add("hidden"); return; }
    var vm = r.vm, q2 = r._req, running = vm.power === "poweredOn", ram0 = Math.round(vm.ram_gb);
    $("rApplyInfo").textContent = t("rz_apply_info", { vm: vm.name, c1: vm.cpu, r1: ram0, c2: q2.cpu, r2: q2.ram });
    var off = needsOffline(vm, q2), w = [];
    if (running) {
      if (!off) w.push(t("rz_running_warn"));
      if (q2.cpu !== vm.cpu && !vm.hotadd_cpu) w.push(t("rz_hotadd_cpu_off"));
      if (q2.ram !== ram0 && !vm.hotadd_ram) w.push(t("rz_hotadd_ram_off"));
      if (q2.cpu < vm.cpu || q2.ram < ram0) w.push(t("rz_decrease"));
    }
    var rw = $("rRunWarn"); rw.textContent = w.join("\n"); rw.style.whiteSpace = "pre-line"; rw.classList.toggle("hidden", !w.length);
    var on = $("rOffNote");
    on.textContent = off ? t("rz_offline_note") + (vm.tools ? "" : "\n\n" + t("rz_offline_notools")) : "";
    on.style.whiteSpace = "pre-line"; on.classList.toggle("hidden", !off);
    var same = q2.cpu === vm.cpu && q2.ram === ram0;
    $("rDo").classList.toggle("hidden", off);
    $("rDo").disabled = same || S.jobBusy;
    $("rDoOff").classList.toggle("hidden", !off);
    $("rDoOff").disabled = !vm.tools || S.jobBusy;
    var wasHidden = box.classList.contains("hidden");
    box.classList.remove("hidden");
    if (wasHidden) box.scrollIntoView({ block: "nearest" });
  }
  function resizeDone(vm, q2) {
    S.cap = null;
    S.vms.forEach(function (x) { if (x.id === vm.id && x.vc === vm.vc) { x.cpu = q2.cpu; x.ram_gb = q2.ram; x.power = "poweredOn" === vm.power ? "poweredOn" : x.power; } });
    if (S.vm && S.vm.id === vm.id) { S.vm.cpu = q2.cpu; S.vm.ram_gb = q2.ram; }
    lastCheck = null; $("rResult").innerHTML = ""; renderVms(); renderVmSel();
  }
  $("rDo").onclick = function () {
    var r = lastCheck; if (!r || !r.fits) return;
    var vm = r.vm, q2 = r._req, running = vm.power === "poweredOn", ram0 = Math.round(vm.ram_gb);
    var txt = t("rz_confirm_text", { vm: vm.name, vc: vm.vc, cluster: vm.cluster, state: t("po_" + vm.power), c1: vm.cpu, r1: ram0, c2: q2.cpu, r2: q2.ram, change: "" });
    if (running) txt += t("rz_confirm_running");
    confirmChange(t("rz_confirm_title"), txt).then(function (change) {
      if (!change) return;
      $("rDo").disabled = true;
      log("lg_resize", { vm: vm.name, c2: q2.cpu, r2: q2.ram });
      api("POST", "/api/vm/resize", Object.assign({ change: change }, q2)).then(function () {
        var m = t("rz_done", { vm: vm.name, c2: q2.cpu, r2: q2.ram, change: t("rz_done_change", { change: change }) });
        logRaw(m); toast(m); resizeDone(vm, q2);
      }, function (e) { fail(e); if (e.data && e.data.message) logRaw(e.data.message); renderApply(); });
    });
  };
  $("rDoOff").onclick = function () {
    var r = lastCheck; if (!r || !r.fits) return;
    var vm = r.vm, q2 = r._req, ram0 = Math.round(vm.ram_gb);
    var txt = t("rz_offline_confirm", { vm: vm.name, vc: vm.vc, cluster: vm.cluster, c1: vm.cpu, r1: ram0, c2: q2.cpu, r2: q2.ram });
    confirmChange(t("rz_offline_btn"), txt).then(function (change) {
      if (!change) return;
      S.jobBusy = true; renderApply();
      log("lg_resize", { vm: vm.name, c2: q2.cpu, r2: q2.ram });
      api("POST", "/api/vm/resize", Object.assign({ change: change, mode: "offline" }, q2)).then(function (res) {
        var seen = 0;
        var tick = function () {
          api("GET", "/api/jobs?id=" + encodeURIComponent(res.job)).then(function (j) {
            for (; seen < j.steps.length; seen++) { var st = j.steps[seen]; logRaw(t("rzj_" + st.code, st.args)); }
            if (j.state === "running") { setTimeout(tick, 2000); return; }
            S.jobBusy = false;
            if (j.state === "done") { var m = t("rz_done", { vm: vm.name, c2: q2.cpu, r2: q2.ram, change: t("rz_done_change", { change: change }) }); logRaw(m); toast(m); resizeDone(vm, q2); }
            else { logRaw(t("lg_error", { msg: j.error })); renderApply(); }
          }, function (e) { S.jobBusy = false; fail(e); renderApply(); });
        };
        tick();
      }, function (e) { S.jobBusy = false; fail(e); renderApply(); });
    });
  };
  var _oldRenderVmSel = renderVmSel;
  renderVmSel = function () { _oldRenderVmSel(); renderCheck(); };

  /* ---------- Rollen ---------- */
  function loadRoles(refresh) {
    var t0 = Date.now();
    log("lg_read_roles", { v: S.sess.vcenters.filter(function (v) { return v.status === "connected"; }).length });
    return api("GET", "/api/roles?" + q({ cond: $("oCond").checked ? 1 : 0, refresh: refresh ? 1 : 0 })).then(function (r) {
      S.roles = r; S.selRole = null; $("oDetail").classList.add("hidden");
      (r.errors || []).forEach(function (e) { log("lg_vc_failed", { vc: e.vcenter, msg: e.error }); });
      renderRoles(); log("lg_done", { sec: ((Date.now() - t0) / 1000).toFixed(1) });
    }, fail);
  }
  var stCls = { OK: "ok", DIFFERENT: "warn", MISSING: "bad", EXISTING: "" };
  function renderRoles() {
    if (!S.roles) return;
    var f = $("oSearch").value.trim().toLowerCase(), mo = $("oMatrix").checked;
    var rows = S.roles.rows.filter(function (r) {
      return (!mo || r.type === "Matrix") && (!f || (r.role + " " + r.vcenter + " " + r.assignments).toLowerCase().indexOf(f) >= 0);
    });
    var vcs = {}; rows.forEach(function (r) { vcs[r.vcenter] = 1; });
    $("oInfo").textContent = t("ro_loaded", { n: rows.length, v: Object.keys(vcs).length }) + " - " + t("ro_select_hint");
    table($("oTable"), "roles", [
      { key: "vcenter", label: "c_vcenter" }, { key: "role", label: "c_role" },
      { key: "type", label: "c_type", fmt: function (r) { return t("type_" + r.type); } },
      { key: "status", label: "c_status", fmt: function (r) { return t("status_" + r.status); }, cls: function (r) { return stCls[r.status]; } },
      { key: "priv_have", label: "c_priv_have", num: true }, { key: "priv_want", label: "c_priv_want", num: true },
      { key: "missing", label: "c_missing", num: true }, { key: "extra", label: "c_extra", num: true },
      { key: "assignments", label: "c_assign" }
    ], rows, {
      selected: function (r) { return S.selRole && S.selRole.vcenter === r.vcenter && S.selRole.role === r.role; },
      onRow: function (r) { S.selRole = r; renderRoles(); loadRoleDetail(r); }, redraw: renderRoles
    });
  }
  var roleDetail = null;
  function loadRoleDetail(r) {
    api("GET", "/api/roles/detail?" + q({ vc: r.vcenter, role: r.role })).then(function (d) { roleDetail = d; renderRoleDetail(); }, fail);
  }
  function renderRoleDetail() {
    var d = roleDetail, box = $("oDetail");
    if (!d || !S.selRole) { box.classList.add("hidden"); return; }
    var list = function (title, arr) {
      return "<h4>" + esc(title) + " (" + arr.length + ")</h4>" + (arr.length ? "<div>" + arr.map(esc).join("<br>") + "</div>" : '<span class="muted">' + esc(t("ro_none")) + "</span>");
    };
    var items = d.assign_items || [];
    var asg = "<h4>" + esc(t("ro_assignments")) + " (" + items.length + ")</h4>" + (items.length ? items.map(function (a, i) {
      return "<div>" + esc((d.assignments || [])[i] || a.principal) + ' <button class="small wr" data-rm="' + i + '">' + esc(t("ro_remove")) + "</button></div>";
    }).join("") : '<span class="muted">' + esc(t("ro_none")) + "</span>");
    var h = "<strong>" + esc(d.vcenter + " / " + d.role) + "</strong> - " + esc(t("status_" + d.status)) + asg;
    if (d.status === "EXISTING") h += list(t("ro_privileges"), d.privileges || []);
    else { h += list(t("ro_missing_priv"), d.missing || []) + list(t("ro_extra_priv"), d.extra || []); if (d.unknown && d.unknown.length) h += list(t("ro_unknown"), d.unknown); }
    box.innerHTML = h; box.classList.remove("hidden");
    box.querySelectorAll("[data-rm]").forEach(function (b) { b.onclick = function () { removeAssignment(items[+b.dataset.rm], (d.assignments || [])[+b.dataset.rm]); }; });
  }
  $("oSearch").addEventListener("input", renderRoles);
  $("oMatrix").addEventListener("change", renderRoles);
  $("oCond").addEventListener("change", function () { loadRoles(true); });
  $("oRefresh").onclick = function () { loadRoles(true); };


  /* ---------- Dialoge ---------- */
  var CHANGE_OK = /^[A-Za-z0-9._\-\/# ]{1,64}$/;
  // withChange: Dialog mit Pflichtfeld Aenderungsnummer; Rueckgabe dann die Nummer (String) oder null
  function confirmBox(title, text, noCancel, withChange) {
    return new Promise(function (resolve) {
      $("confirmTitle").textContent = title; $("confirmText").textContent = text;
      $("confirmCancel").classList.toggle("hidden", !!noCancel);
      var ci = $("confirmChange"), okBtn = $("confirmOk");
      $("confirmChangeBox").classList.toggle("hidden", !withChange);
      $("confirmChangeHint").classList.toggle("hidden", !withChange);
      var valid = function () { okBtn.disabled = !!withChange && !CHANGE_OK.test(ci.value.trim()); };
      if (withChange) ci.value = "";
      ci.oninput = valid; valid();
      ci.onkeydown = function (ev) { if (ev.key === "Enter" && !okBtn.disabled) { ev.preventDefault(); okBtn.click(); } };
      var dlg = $("confirmDlg"); dlg.classList.remove("hidden");
      var done = function (v) {
        dlg.classList.add("hidden"); okBtn.onclick = $("confirmCancel").onclick = ci.oninput = ci.onkeydown = null;
        if (withChange) { resolve(v ? ci.value.trim() : null); } else resolve(v);
      };
      okBtn.onclick = function () { done(true); };
      $("confirmCancel").onclick = function () { done(false); };
      (withChange ? ci : okBtn).focus();
    });
  }
  function confirmChange(title, text) { return confirmBox(title, text, false, true); }
  function openAd(vc, current) {
    return new Promise(function (resolve) {
      var dlg = $("adDlg"), sel = $("adDomain");
      $("adList").innerHTML = ""; $("adInfo").textContent = t("ad_hint"); $("adSel").value = current || "";
      $("adQuery").value = /\\(.+)$/.test(current || "") ? current.split("\\").pop() : "";
      dlg.classList.remove("hidden");
      var pre = /^(.+)\\/.test(current || "") ? current.split("\\")[0] : "";
      api("GET", "/api/ad/domains?" + q({ vc: vc })).then(function (r) {
        sel.innerHTML = r.domains.map(function (d) { return '<option>' + esc(d) + "</option>"; }).join("");
        var pick = r.domains.indexOf(pre) >= 0 ? pre : (r.domains.filter(function (d) { return !/^(vsphere\.local|localos|localhost)$/i.test(d); })[0] || r.domains[0]);
        if (pick) sel.value = pick;
        S.adVc = r.vc;
      }, fail);
      var finish = function (v) { dlg.classList.add("hidden"); $("adOk").onclick = $("adCancel").onclick = $("adGo").onclick = null; resolve(v); };
      var go = function () {
        var qq = $("adQuery").value.trim();
        if (qq.length < 2) { $("adInfo").textContent = t("err_query_too_short"); return; }
        api("GET", "/api/ad/groups?" + q({ vc: S.adVc || vc, domain: sel.value, q: qq })).then(function (r) {
          $("adInfo").textContent = t("ad_hits", { n: r.groups.length, dom: sel.value });
          $("adList").innerHTML = r.groups.map(function (g, i) { return '<div data-i="' + i + '">' + esc(g.principal + (g.full_name ? "   (" + g.full_name + ")" : "")) + "</div>"; }).join("");
          $("adList").querySelectorAll("div").forEach(function (dv) {
            dv.onclick = function () { $("adSel").value = r.groups[+dv.dataset.i].principal; $("adList").querySelectorAll("div").forEach(function (x) { x.classList.remove("sel"); }); dv.classList.add("sel"); };
            dv.ondblclick = function () { $("adSel").value = r.groups[+dv.dataset.i].principal; finish($("adSel").value.trim() || null); };
          });
        }, function (e) { $("adInfo").textContent = errText(e); });
      };
      $("adGo").onclick = go;
      $("adQuery").onkeydown = function (ev) { if (ev.key === "Enter") { ev.preventDefault(); go(); } };
      $("adOk").onclick = function () { finish($("adSel").value.trim() || null); };
      $("adCancel").onclick = function () { finish(null); };
    });
  }

  /* ---------- Deployment ---------- */
  function fillSel(id, items, valKey, textFn) {
    var sel = $(id), old = sel.value;
    sel.innerHTML = items.map(function (x) { var v = valKey ? x[valKey] : x; return '<option value="' + esc(v) + '">' + esc(textFn ? textFn(x) : v) + "</option>"; }).join("");
    if (old && Array.prototype.some.call(sel.options, function (o) { return o.value === old; })) sel.value = old;
  }
  function dpRender() {
    if (D.ov) {
      var o = D.opts;
      if (o) {
        fillSel("dTpl", o.templates);
        fillSel("dDs", o.datastores, "name", function (d) { return t("dp_ds_fmt", { name: d.name, free: d.free_gb, cap: d.cap_gb }); });
        fillSel("dFolder", o.folders, "id", function (f) { return f.path; });
        fillSel("dNet", o.networks);
      }
      var vc = D.ov.vcenters.filter(function (v) { return v.vc === $("dVc").value; })[0];
      var sp = $("dSpec"), old = sp.value;
      sp.innerHTML = '<option value="">' + esc(t("dp_spec_none")) + "</option>" + ((vc && vc.specs) || []).map(function (x) { return '<option>' + esc(x) + "</option>"; }).join("");
      sp.value = old;
    }
    dpSyncSize();
  }
  function dpLoadOverview() {
    return api("GET", "/api/deploy/overview").then(function (r) {
      D.ov = r;
      (r.errors || []).forEach(function (e) { log("lg_vc_failed", { vc: e.vcenter, msg: e.error }); });
      fillSel("dVc", r.vcenters.map(function (v) { return v.vc; }));
      return dpFillClusters();
    }, fail);
  }
  function dpFillClusters() {
    var vc = D.ov.vcenters.filter(function (v) { return v.vc === $("dVc").value; })[0];
    var wl = $("dWl").value, old = $("dCluster").value, list = (vc ? vc.clusters : []).slice();
    var ord = { preferred: 0, possible: 1, avoid: 2 };
    list.sort(function (x, y) { return ord[placeOf(x, wl)] - ord[placeOf(y, wl)] || x.localeCompare(y); });
    $("dCluster").innerHTML = list.map(function (c) {
      var p = placeOf(c, wl), mark = wl === "other" ? "" : (p === "preferred" ? " \u2605" : (p === "avoid" ? " \u26A0" : ""));
      return '<option value="' + esc(c) + '">' + esc(c + mark) + "</option>";
    }).join("");
    if (old && list.indexOf(old) >= 0) $("dCluster").value = old;
    return dpLoadOptions();
  }
  function dpLoadOptions() {
    var vc = $("dVc").value, cl = $("dCluster").value;
    if (!vc || !cl) { D.opts = null; dpRender(); return Promise.resolve(); }
    return api("GET", "/api/deploy/options?" + q({ vc: vc, cluster: cl })).then(function (o) { D.opts = o; dpRender(); }, fail);
  }
  function dpSyncSize() {
    var cpu = parseInt($("dCpu").value, 10), ram = parseInt($("dRam").value, 10), box = $("dSize");
    var ts = (S.sess && S.sess.tshirts) || [];
    fillSel("dTs", [{ i: "", n: t("cap_custom") }].concat(ts.map(function (x, i) { return { i: String(i), n: x.name + " (" + x.vcpu + " / " + x.ram_gb + " GB)" }; })), "i", function (x) { return x.n; });
    var idx = ""; ts.forEach(function (x, i) { if (x.vcpu === cpu && x.ram_gb === ram) idx = String(i); });
    $("dTs").value = idx;
    if (!cpu || !ram) { box.classList.add("hidden"); return; }
    var hit = ts.filter(function (x) { return x.vcpu === cpu && x.ram_gb === ram; })[0];
    var info;
    if (hit) info = { code: "size_tshirt", args: { name: hit.name }, level: "ok" };
    else info = null;
    if (info) { box.textContent = t(info.code, info.args); box.className = "note ok"; }
    else { box.className = "note hidden"; }
  }
  function dpReq() {
    return {
      vc: $("dVc").value, cluster: $("dCluster").value, template: $("dTpl").value, datastore: $("dDs").value,
      folder: $("dFolder").value, network: $("dNet").value, spec: $("dSpec").value,
      cpu: parseInt($("dCpu").value, 10) || 0, ram: parseInt($("dRam").value, 10) || 0,
      thin: $("dThin").checked, power: $("dPower").checked, notes: $("dNotes").value.trim(),
      names: $("dNames").value.split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean),
      ht: $("cHt").checked, off: $("cOff").checked, oc: parseFloat($("cOc").value) || 1,
      wl: $("dWl").value
    };
  }
  function dpProblemText(p) {
    return t("dpp_" + p.code, p.args);
  }
  function dpWarnText(w) {
    if (w.code === "size") return t("dpw_size", { text: sizeText({ code: w.args.hint, args: {}, vram: w.args.vram }) });
    return t("dpw_" + w.code, w.args);
  }
  function dpShowCheck(r) {
    var h = "";
    if (r.problems.length) h += "<h4>" + esc(t("dp_problems")) + '</h4><ul class="res-list err">' + r.problems.map(function (p) { return "<li>" + esc(dpProblemText(p)) + "</li>"; }).join("") + "</ul>";
    if (r.warnings.length) h += "<h4>" + esc(t("dp_warnings")) + '</h4><ul class="res-list warn">' + r.warnings.map(function (w) { return "<li>" + esc(dpWarnText(w)) + "</li>"; }).join("") + "</ul>";
    if (!r.problems.length) h = '<div class="note ok">' + esc(t("dp_check_ok")) + "</div>" + h;
    $("dResult").innerHTML = h;
    logRaw("-".repeat(40));
    r.problems.forEach(function (p) { logRaw(t("dp_err_fmt", { t: dpProblemText(p) })); });
    r.warnings.forEach(function (w) { logRaw(t("dp_warn_fmt", { t: dpWarnText(w) })); });
  }
  function dpCheck() {
    var rq = dpReq();
    log("dp_check_log", { n: rq.names.length, cpu: rq.cpu, ram: rq.ram, cluster: rq.cluster || "-" });
    if (!rq.cpu || !rq.ram) return Promise.resolve(null);
    return api("POST", "/api/deploy/check", rq).then(function (r) { dpShowCheck(r); return { rq: rq, r: r }; }, function (e) { fail(e); return null; });
  }
  function dpRun() {
    if (D.busy) return;
    D.busy = true; $("dRun").disabled = $("dCheck").disabled = true;
    dpCheck().then(function (c) {
      if (!c || c.r.problems.length) return null;
      var rq = c.rq;
      var txt = t("dp_confirm_text", { n: rq.names.length, tpl: rq.template, names: rq.names.join(", "), cpu: rq.cpu, ram: rq.ram, vc: rq.vc, cluster: rq.cluster, ds: rq.datastore, folder: $("dFolder").selectedOptions[0].text, net: rq.network || "-", power: t(rq.power ? "yes" : "no") });
      if (c.r.warnings.length) txt += "\n\n" + t("dp_warn_list") + "\n- " + c.r.warnings.map(dpWarnText).join("\n- ");
      return confirmChange(t("dp_confirm_title"), txt).then(function (change) {
        if (!change) { logRaw(t("dp_cancelled")); return null; }
        var ok = 0, failed = 0, chain = Promise.resolve();
        rq.names.forEach(function (name, i) {
          chain = chain.then(function () {
            log("lg_step", { n: i + 1, t: rq.names.length, text: t("dp_progress", { i: i + 1, t: rq.names.length, name: name }) });
            logRaw(t("dp_vm_start", { name: name }));
            return api("POST", "/api/deploy/vm", Object.assign({}, rq, { names: [name], change: change })).then(function () { ok++; logRaw(t("dp_vm_ok", { name: name })); },
              function (e) { failed++; logRaw(t("dp_vm_fail", { name: name, msg: (e.data && e.data.message) || errText(e) })); });
          });
        });
        return chain.then(function () { S.cap = null; logRaw(t("dp_done", { ok: ok, fail: failed })); toast(t("dp_done", { ok: ok, fail: failed })); });
      });
    }).then(function () { D.busy = false; $("dRun").disabled = $("dCheck").disabled = false; }, function () { D.busy = false; $("dRun").disabled = $("dCheck").disabled = false; });
  }
  $("dVc").onchange = dpFillClusters;
  $("dCluster").onchange = dpLoadOptions;
  $("dWl").onchange = function () { dpFillClusters(); };
  $("dTpl").onchange = function () { var g = guessWl($("dTpl").value); if (g !== "other" && $("dWl").value !== g) { $("dWl").value = g; dpFillClusters(); } };
  $("dCheck").onclick = function () { dpCheck(); };
  $("dRun").onclick = dpRun;
  $("dTs").onchange = function () { var v = $("dTs").value; if (v === "") return; var x = S.sess.tshirts[+v]; $("dCpu").value = x.vcpu; $("dRam").value = x.ram_gb; dpSyncSize(); };
  $("dCpu").addEventListener("input", dpSyncSize); $("dRam").addEventListener("input", dpSyncSize);
  $("dGen").onclick = function () {
    var p = $("dPrefix").value.trim(); if (!p) return;
    var st = parseInt($("dStart").value, 10) || 0, dg = parseInt($("dDigits").value, 10) || 2, n = parseInt($("dCount").value, 10) || 1, out = [];
    for (var i = 0; i < n; i++) { var x = String(st + i); while (x.length < dg) x = "0" + x; out.push(p + x); }
    $("dNames").value = out.join("\n");
  };
  $("cToDeploy").onclick = function () {
    var r = S.selRow; if (!r) return;
    $("dWl").value = $("cWl").value;
    $("dCpu").value = $("cCpu").value; $("dRam").value = $("cRam").value; $("dCount").value = $("cCount").value;
    switchTab("deploy");
    var go = function () {
      $("dVc").value = r.vcenter; return dpFillClusters().then(function () { $("dCluster").value = r.cluster; return dpLoadOptions(); });
    };
    (D.ov ? Promise.resolve() : dpLoadOverview()).then(go).then(dpSyncSize);
  };

  /* ---------- Rollen: Aenderungen ---------- */
  function visibleRoles() {
    var f = $("oSearch").value.trim().toLowerCase(), mo = $("oMatrix").checked;
    return S.roles.rows.filter(function (r) { return (!mo || r.type === "Matrix") && (!f || (r.role + " " + r.vcenter + " " + r.assignments).toLowerCase().indexOf(f) >= 0); });
  }
  function applyRoles(rows) {
    var todo = rows.filter(function (r) { return r.type === "Matrix" && (r.status === "MISSING" || r.status === "DIFFERENT"); });
    if (!todo.length) { toast(t("ro_apply_none")); return; }
    var nNew = todo.filter(function (r) { return r.status === "MISSING"; }).length, nUpd = todo.length - nNew;
    var nRem = todo.reduce(function (a, r) { return a + (r.status === "DIFFERENT" ? (r.extra || 0) : 0); }, 0);
    confirmChange(t("ro_apply_title"), t("ro_apply_confirm", { "new": nNew, upd: nUpd, rem: nRem })).then(function (change) {
      if (!change) return;
      api("POST", "/api/roles/apply", { change: change, items: todo.map(function (r) { return { vc: r.vcenter, role: r.role }; }) }).then(function (res) {
        var ok = 0, bad = 0;
        res.results.forEach(function (x) {
          if (x.ok) { ok++; log("ro_apply_one", { vc: x.vc, role: x.role, action: t(x.action === "create" ? "ro_act_create" : "ro_act_update") }); }
          else { bad++; logRaw(t("lg_error", { msg: x.vc + " / " + x.role + ": " + x.message })); }
        });
        log("ro_apply_done", { ok: ok, fail: bad });
        loadRoles(true);
      }, fail);
    });
  }
  function removeAssignment(it, text) {
    var r = S.selRole; if (!it || !r) return;
    confirmChange(t("ro_remove_title"), t("ro_remove_confirm", { text: text || it.principal })).then(function (change) {
      if (!change) return;
      api("POST", "/api/roles/remove", { change: change, vc: r.vcenter, principal: it.principal, group: it.group, entity_ref: it.entity_ref }).then(function () {
        log("ro_removed_log", { g: it.principal, role: r.role, vc: r.vcenter });
        loadRoles(true);
        var keep = r; setTimeout(function () { S.selRole = keep; loadRoleDetail(keep); }, 400);
      }, fail);
    });
  }
  $("oApplySel").onclick = function () { if (!S.selRole) { toast(t("ro_select_first")); return; } applyRoles([S.selRole]); };
  $("oApplyAll").onclick = function () { if (S.roles) applyRoles(visibleRoles()); };
  $("oAssign").onclick = function () {
    var r = S.selRole; if (!r) { toast(t("ro_select_first")); return; }
    if (r.status === "MISSING") { toast(t("ro_missing_first")); return; }
    var prop = $("oProp").checked;
    openAd(r.vcenter, S.lastGroup || "").then(function (grp) {
      if (!grp) return;
      S.lastGroup = grp;
      return api("POST", "/api/roles/assign", { vc: r.vcenter, role: r.role, principal: grp, propagate: prop, preview: true }).then(function (pv) {
        var txt = t("ro_assign_confirm", { g: grp, role: r.role, vc: r.vcenter, prop: t(prop ? "ro_prop_yes" : "ro_prop_no") });
        if (pv.plan.action === "same") { toast(t("ro_unchanged_log", { g: grp, role: r.role, vc: r.vcenter })); return; }
        if (pv.plan.action === "replace") txt += "\n\n" + t("ro_replace_warn", { g: grp, old: pv.plan.old_role });
        return confirmChange(t("ro_assign_title"), txt).then(function (change) {
          if (!change) return;
          return api("POST", "/api/roles/assign", { change: change, vc: r.vcenter, role: r.role, principal: grp, propagate: prop }).then(function () {
            log("ro_assigned_log", { g: grp, role: r.role, vc: r.vcenter }); loadRoles(true);
            setTimeout(function () { loadRoleDetail(r); }, 400);
          });
        });
      });
    }).catch(fail);
  };
  $("oAssignAll").onclick = function () {
    var sel = $("allRole");
    sel.innerHTML = (S.sess.matrix_roles || []).map(function (n) { return '<option value="' + esc(n.replace(/\s/g, "")) + '">' + esc(n) + "</option>"; }).join("");
    $("allGroup").value = S.lastGroup || ""; $("allProp").checked = $("oProp").checked;
    $("allDlg").classList.remove("hidden");
  };
  $("allCancel").onclick = function () { $("allDlg").classList.add("hidden"); };
  $("allFind").onclick = function () {
    var vc = S.sess.vcenters.filter(function (v) { return v.status === "connected"; })[0];
    openAd(vc ? vc.name : "", $("allGroup").value).then(function (g) { if (g) $("allGroup").value = g; });
  };
  $("allForm").onsubmit = function (ev) {
    ev.preventDefault();
    var grp = $("allGroup").value.trim(), prop = $("allProp").checked, role = $("allRole").value;
    if (!grp) return;
    S.lastGroup = grp; $("allDlg").classList.add("hidden");
    var body = { role: role, principal: grp, propagate: prop };
    api("POST", "/api/roles/assign_all", body).then(function (pv) {
      var lines = pv.plans.map(function (p) {
        var tx = t("ro_plan_" + p.action, { old: p.old_role });
        return p.vc.padEnd(28) + " " + p.role + "  ->  " + tx;
      }).join("\n");
      var n = pv.plans.filter(function (p) { return p.action === "new" || p.action === "replace"; }).length;
      var pr = t(prop ? "ro_prop_yes" : "ro_prop_no");
      if (!n) return confirmBox(t("ro_all_title"), t("ro_all_nothing", { lines: lines }), true);
      return confirmChange(t("ro_all_title"), t("ro_all_confirm", { g: grp, prop: pr, lines: lines, n: n })).then(function (change) {
        if (!change) return;
        return api("POST", "/api/roles/assign_all", Object.assign({ execute: true, change: change }, body)).then(function (ex) {
          var ok = ex.plans.filter(function (p) { return p.ok; }).length, bad = ex.plans.filter(function (p) { return p.ok === false; });
          bad.forEach(function (p) { logRaw(t("lg_error", { msg: p.vc + ": " + p.message })); });
          log("ro_all_done", { g: grp, n: ok, fail: bad.length });
          loadRoles(true);
        });
      });
    }).catch(fail);
  };

  /* ---------- Login / Logout ---------- */
  var lastLoginStatus = null;
  function renderLoginStatus() {
    $("loginStatus").innerHTML = (lastLoginStatus || []).map(function (v) {
      var ok = v.status === "connected";
      return '<li><span class="dot ' + (ok ? "g" : "r") + '"></span>' + esc(v.name) + (v.error ? " - " + esc(v.error) : "") + "</li>";
    }).join("");
  }
  $("loginForm").onsubmit = function (ev) {
    ev.preventDefault();
    var b = $("loginBtn"); b.disabled = true; b.textContent = t("logging_in");
    $("loginErr").classList.add("hidden");
    api("POST", "/api/login", { username: $("lu").value, password: $("lp").value }).then(function () {
      $("lp").value = ""; lastLoginStatus = null;
      return loadSession().then(function () {
        var n = S.sess.vcenters.filter(function (v) { return v.status === "connected"; }).length;
        log("lg_login_ok", { user: S.sess.user, n: n, t: S.sess.vcenters.length });
        S.sess.vcenters.forEach(function (v) { if (v.status !== "connected") log("lg_vc_failed", { vc: v.name, msg: v.error }); });
      });
    }).catch(function (e) {
      if (!e.data) { e.data = { error: "server_error", message: e.message }; }
      var box = $("loginErr"); box.textContent = errText(e); box.dataset.key = "err_" + (e.data.error || ""); box.classList.remove("hidden");
      lastLoginStatus = e.data.status || null; renderLoginStatus();
    }).then(function () { b.disabled = false; b.textContent = t("login"); });
  };
  $("logoutBtn").onclick = function () { api("POST", "/api/logout", {}).then(function () { S.logs = []; toLogin(); }, function () { toLogin(); }); };

  /* ---------- Start ---------- */
  document.querySelectorAll(".brand img").forEach(function (i) {
    if (i.complete && i.naturalWidth === 0) i.remove(); else i.addEventListener("error", function () { i.remove(); });
  });
  applyStatic();
  api("GET", "/api/meta").then(function (m) { S.meta = m; renderDemo(); renderSessInfo(); renderStale(); }, function () { /* ignore */ });
  api("GET", "/api/session").then(function (s) { S.sess = s; document.body.classList.toggle("ro", !s.write); show("app"); $("who").textContent = s.user; applyStatic(); switchTab("conn"); },
    function () { toLogin(); });
})();
