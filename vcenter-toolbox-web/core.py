"""Fachlogik der vCenter Toolbox (Web): Kapazitaet N+1, Placement, VM-Anpassung, Rollen-Matrix.

Reine Funktionen ohne vSphere-Abhaengigkeit - dadurch testbar (siehe tests/test_core.py).
Meldungen werden als Codes + Argumente geliefert; die Uebersetzung (DE/EN/FR/PT) macht das Frontend.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- T-Shirt-Sizes (vCPU:vRAM)
_TS_DEF = [
    (4, [("XS", 1), ("S", 2), ("M", 4), ("L", 8), ("XL", 16), ("XXL", 32)]),
    (8, [("XS", 1), ("S", 2), ("M", 4), ("L", 8), ("XL", 16), ("XXL", 32)]),
    (32, [("XS", 1), ("S", 2), ("M", 4), ("L", 8), ("XL", 16)]),
]
TSHIRTS = [
    {"name": f"1:{ratio} {size}", "vcpu": cpu, "ram_gb": cpu * ratio}
    for ratio, sizes in _TS_DEF
    for size, cpu in sizes
]


def _py_round(x: float) -> int:
    """Wie [math]::Round in PowerShell (Banker's Rounding) - Python round() verhaelt sich genauso."""
    return int(round(x))


# ---------------------------------------------------------------- vRAM-Regeln
def vram_info(cpu: int, ram: float) -> dict[str, Any]:
    if cpu < 1 or ram <= 0:
        return {"valid": False, "code": "", "args": {}}
    r = ram / cpu
    for x in (4, 8, 32):
        if r == x:
            return {"valid": True, "code": "vram_valid", "args": {"ratio": f"1:{x}"}}
    for x in (4, 8, 32):
        if x > r:
            return {"valid": False, "code": "vram_billed", "args": {"ratio": f"1:{x}", "cpu": cpu, "gb": cpu * x}}
    return {"valid": False, "code": "vram_over32", "args": {}}


def size_hint(cpu: int, ram: float) -> dict[str, Any]:
    vi = vram_info(cpu, ram)
    ts = next((t for t in TSHIRTS if t["vcpu"] == cpu and t["ram_gb"] == ram), None)
    if ts:
        return {"level": "ok", "code": "size_tshirt", "args": {"name": ts["name"]}, "vram": vi}
    if vi["valid"]:
        return {"level": "warn", "code": "size_custom_warn", "args": {}, "vram": vi}
    return {"level": "bad", "code": "size_custom_bad", "args": {}, "vram": vi}


# ---------------------------------------------------------------- Cluster-Ratio
def cap_rule(vc: str, name: str, overrides: dict[str, float]) -> dict[str, Any]:
    k = f"{vc}|{name}"
    if k in overrides:
        return {"typ": "MANUELL", "ratio": float(overrides[k])}
    if re.search(r"HANA|MAX", name, re.I):
        return {"typ": "MAX", "ratio": 1.0}
    if re.search(r"PERF", name, re.I):
        return {"typ": "PERF", "ratio": 2.0}
    if re.search(r"STD", name, re.I):
        return {"typ": "STD", "ratio": 5.0}
    return {"typ": "UNBEKANNT", "ratio": 1.0}


# ---------------------------------------------------------------- Platzierungsregeln
WORKLOADS = ("windows", "linux", "vdi", "other")
_KIND_WANT = {"windows": "WIN", "linux": "UNIX", "vdi": "VDI"}


def _has_token(name: str, token: str) -> bool:
    return re.search(rf"(?<![A-Z]){token}(?![A-Z])", name.upper()) is not None


def cluster_kind(name: str) -> str | None:
    """WIN / UNIX / VDI aus dem Clusternamen (None = neutral, dort darf ggf. alles laufen)."""
    for k in ("WIN", "UNIX", "VDI", "HANA"):
        if _has_token(name, k):
            return k
    return None


KIND_LABEL = {"WIN": "WIN", "UNIX": "UNIX", "VDI": "VDI", "HANA": "SAP-Zertifiziert"}
SITES = ("LEV", "DUS", "LPZ", "TAU")


def sites_of(raw: dict) -> list[str]:
    """Standorte (LEV/DUS/LPZ/TAU) aus Clustername oder Hostgruppen-Namen."""
    texts = [raw["cluster"]] + list(raw.get("grp_names") or []) + [g["name"] for g in (raw.get("rz") or [])]
    return [x for x in SITES if any(_has_token(t, x) for t in texts)]


def is_mirror(name: str) -> bool:
    return _has_token(name, "MIR")


def placement(name: str, wl: str) -> str:
    """preferred | possible | avoid"""
    want = _KIND_WANT.get(wl)
    if not want:
        return "possible"
    kind = cluster_kind(name)
    if kind == want:
        return "preferred"
    return "possible" if kind is None else "avoid"


def guess_workload(template: str) -> str:
    n = template.lower()
    if re.search(r"vdi|horizon|desktop", n):
        return "vdi"
    if re.search(r"win|w2k|server20", n):
        return "windows"
    if re.search(r"linux|rhel|redhat|centos|rocky|alma|ubuntu|debian|sles|suse|oel|oracle", n):
        return "linux"
    return "other"


def rz_list(raw: dict) -> list[dict]:
    """RZ-Gruppen eines gespiegelten Clusters (aus DRS-Hostgruppen '<RZ>_Hosts'); sonst []."""
    return list(raw.get("rz") or []) if is_mirror(raw["cluster"]) else []


class RatioStore:
    """Manuell gesetzte Ratios (JSON-Datei, von allen Admins gemeinsam genutzt)."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> dict[str, float]:
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                data = json.load(f)
            return {str(k): float(v) for k, v in data.items()}
        except (OSError, ValueError):
            return {}

    def set(self, vc: str, cluster: str, ratio: float | None) -> None:
        with self._lock:
            data = self.load()
            key = f"{vc}|{cluster}"
            if ratio is None:
                data.pop(key, None)
            else:
                data[key] = float(ratio)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)


# ---------------------------------------------------------------- Kapazitaet (N+1)
def calc_cap(raw: dict, rule: dict, ht: bool, count_off: bool, oc: float) -> dict[str, Any]:
    tot_cpu = raw["thr_tot"] if ht else raw["cores_tot"]
    max_cpu = raw["thr_max"] if ht else raw["cores_max"]
    rz = rz_list(raw)
    if len(rz) >= 2:
        # gespiegelt (MIR): nach Ausfall eines RZ muss das andere alles tragen - N+1 je RZ, der kleinere RZ zaehlt
        cpu_rz, ram_rz = [], []
        for g in rz:
            t_c = g["thr_tot"] if ht else g["cores_tot"]
            m_c = g["thr_max"] if ht else g["cores_max"]
            ok = g["act"] >= 2
            cpu_rz.append(t_c - m_c if ok else 0)
            ram_rz.append(g["ram_tot"] - g["ram_max"] if ok else 0)
        use_cpu, use_ram = min(cpu_rz), min(ram_rz)
    elif raw["act"] >= 2:
        use_cpu = tot_cpu - max_cpu
        use_ram = raw["ram_tot"] - raw["ram_max"]
    else:
        use_cpu = 0
        use_ram = 0
    used_cpu = raw["cpu_all"] if count_off else raw["cpu_on"]
    used_ram = raw["ram_all"] if count_off else raw["ram_on"]
    max_vcpu = math.floor(use_cpu * rule["ratio"])
    ram_cap = _py_round(use_ram * oc)
    used_ram_r = _py_round(used_ram)
    return {
        "tot_cpu": tot_cpu, "use_cpu": use_cpu, "max_vcpu": max_vcpu, "used_cpu": used_cpu,
        "free_cpu": max_vcpu - used_cpu, "ram_cap": ram_cap, "used_ram": used_ram_r,
        "free_ram": ram_cap - used_ram_r, "host_cpu_max": max_cpu,
        "used_vms": raw["vms_all"] if count_off else raw["vms_on"],
    }


def hosts_fitting(raw: dict, need_ram: float) -> int:
    """Hosts mit genug RAM. Gespiegelt: Minimum ueber die RZ (die VM muss in jedem RZ laufen koennen)."""
    rz = rz_list(raw)
    if len(rz) >= 2:
        return min(sum(1 for r in g["host_rams"] if r >= need_ram) for g in rz)
    return sum(1 for r in raw.get("host_rams", []) if r >= need_ram)


def cap_rows(raws: list[dict], overrides: dict[str, float], ht: bool, off: bool, oc: float,
             need_cpu: int, need_ram: float, count: int, wl: str = "other") -> list[dict]:
    rows = []
    for r in raws:
        rule = cap_rule(r["vc"], r["cluster"], overrides)
        c = calc_cap(r, rule, ht, off, oc)
        hosts_ok = hosts_fitting(r, need_ram)
        fit_cpu = math.floor(c["free_cpu"] / need_cpu) if need_cpu > 0 else 9999
        fit_ram = math.floor(c["free_ram"] / need_ram) if need_ram > 0 else 9999
        fit = max(0, min(fit_cpu, fit_ram))
        if hosts_ok == 0:
            fit = 0   # eine VM muss auf EINEN Host passen
        if fit >= count and hosts_ok >= 2:
            fits = "yes"
        elif fit >= count and hosts_ok == 1:
            fits = "limited"   # kein HA-Neustart nach Hostausfall
        else:
            fits = "no"
        ratio_now = f"1:{c['used_cpu'] / c['use_cpu']:.2f}" if c["use_cpu"] > 0 else "n/a"
        rows.append({
            "vcenter": r["vc"], "cluster": r["cluster"], "typ": rule["typ"], "ratio": f"1:{rule['ratio']:g}",
            "ratio_now": ratio_now, "hosts": r["hosts"], "hosts_active": r["act"],
            "pcpu_total": int(c["tot_cpu"]), "pcpu_n1": int(c["use_cpu"]), "vcpu_max": int(c["max_vcpu"]),
            "vcpu_used": int(c["used_cpu"]), "vcpu_free": int(c["free_cpu"]),
            "ram_total": _py_round(r["ram_tot"]), "ram_n1": int(c["ram_cap"]), "ram_used": int(c["used_ram"]),
            "ram_free": int(c["free_ram"]), "vms": int(c["used_vms"]),
            "max_vms": int(fit), "hosts_ram_ok": hosts_ok, "fits": fits,
            "kind": KIND_LABEL.get(cluster_kind(r["cluster"]) or "", ""), "site": "/".join(sites_of(r)), "mirror": is_mirror(r["cluster"]),
            "rz": [g["name"] for g in rz_list(r)], "rz_missing": is_mirror(r["cluster"]) and len(rz_list(r)) < 2,
            "place": placement(r["cluster"], wl),
        })
    return rows


_PLACE_ORDER = {"preferred": 0, "possible": 1, "avoid": 2}


def recommend(rows: list[dict], limit: int = 5) -> list[dict]:
    """Passende Cluster (fits yes/limited), bevorzugte zuerst, dann nach freien vCPU."""
    ok = [r for r in rows if r["fits"] in ("yes", "limited") and r["place"] != "avoid"]
    ok.sort(key=lambda r: (_PLACE_ORDER[r["place"]], r["fits"] != "yes", -r["vcpu_free"]))
    return [{"vcenter": r["vcenter"], "cluster": r["cluster"], "place": r["place"], "fits": r["fits"]} for r in ok[:limit]]


# ---------------------------------------------------------------- VM-Anpassung
def resize_check(raw: dict, rule: dict, vm: dict, new_cpu: int, new_ram: int,
                 ht: bool, off: bool, oc: float) -> dict[str, Any]:
    calc = calc_cap(raw, rule, ht, off, oc)
    cur_cpu = int(vm["cpu"])
    cur_ram = _py_round(vm["ram_gb"])
    power_on = vm["power"] == "poweredOn"
    counted = off or power_on
    delta_cpu = new_cpu - (cur_cpu if counted else 0)
    delta_ram = new_ram - (cur_ram if counted else 0)
    after_cpu = calc["free_cpu"] - delta_cpu
    after_ram = calc["free_ram"] - delta_ram
    ok_cpu = after_cpu >= 0
    ok_ram = after_ram >= 0
    host_ram_max = int(math.floor(raw["ram_max"]))
    host_rams = raw.get("host_rams", [])
    cur_fit = hosts_fitting(raw, cur_ram)
    new_fit = hosts_fitting(raw, new_ram)

    def res(ok: bool) -> str:
        return "OK" if ok else "NOT_ENOUGH"

    rows = [
        {"key": "cpu_cluster", "cur": cur_cpu, "new": new_cpu, "delta": delta_cpu,
         "free_before": int(calc["free_cpu"]), "free_after": int(after_cpu), "result": res(ok_cpu)},
        {"key": "ram_cluster", "cur": cur_ram, "new": new_ram, "delta": delta_ram,
         "free_before": int(calc["free_ram"]), "free_after": int(after_ram), "result": res(ok_ram)},
    ]
    if calc["host_cpu_max"] > 0:
        rows.append({"key": "host_cpu", "cur": cur_cpu, "new": new_cpu, "delta": new_cpu - cur_cpu,
                     "free_before": int(calc["host_cpu_max"]), "free_after": int(calc["host_cpu_max"] - new_cpu),
                     "result": "OK" if new_cpu <= calc["host_cpu_max"] else "CHECK"})
    if raw["act"] > 0:
        rows.append({"key": "host_ram", "cur": cur_ram, "new": new_ram, "delta": new_ram - cur_ram,
                     "free_before": host_ram_max, "free_after": host_ram_max - new_ram,
                     "result": res(new_ram <= host_ram_max)})
    rows.append({"key": "hosts_fit", "cur": cur_fit, "new": new_fit, "delta": new_fit - cur_fit,
                 "free_before": new_fit, "free_after": new_fit - 1,
                 "result": "OK" if new_fit >= 2 else ("CHECK" if new_fit == 1 else "NOT_ENOUGH")})

    hints: list[dict] = []
    fatal = False
    if new_fit == 1 and new_ram <= host_ram_max:
        hints.append({"code": "only_one_host", "args": {"ram": new_ram}})
    if new_ram > host_ram_max and raw["act"] > 0:
        hints.append({"code": "ram_gt_host", "args": {"ram": new_ram, "host": host_ram_max}})
        fatal = True
    if calc["host_cpu_max"] > 0 and new_cpu > calc["host_cpu_max"]:
        hints.append({"code": "vcpu_gt_host", "args": {"cpu": new_cpu, "host": int(calc["host_cpu_max"])}})
    sh = size_hint(new_cpu, float(new_ram))
    if sh["level"] != "ok":
        hints.append({"code": "size", "args": {"hint": sh["code"], "vram": sh["vram"]}})
    if not counted and not power_on:
        hints.append({"code": "vm_off_not_counted", "args": {}})
    if power_on:
        hints.append({"code": "vm_on_hotadd", "args": {}})
    if raw["act"] < 2:
        hints.append({"code": "cluster_lt2", "args": {}})
    if is_mirror(raw["cluster"]) and len(rz_list(raw)) < 2:
        hints.append({"code": "mirror_rz_missing", "args": {}})

    fits = ok_cpu and ok_ram and not fatal
    return {
        "fits": fits,
        "cluster": {"name": raw["cluster"], "typ": rule["typ"], "ratio": f"1:{rule['ratio']:g}",
                    "hosts_active": raw["act"], "hosts": raw["hosts"]},
        "rows": rows, "hints": hints,
    }


# ---------------------------------------------------------------- Rollen
class Matrix:
    def __init__(self, path: str | None = None):
        path = path or os.path.join(HERE, "matrix.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.roles: list[str] = data["roles"]
        self.rows: list[dict] = data["rows"]

    def target_ids(self, index: int, cond: bool) -> set[str]:
        out: set[str] = set()
        for r in self.rows:
            c = r["codes"][index]
            if c in ("X", "*") or (c == "~" and cond):
                out.update(r["privileges"])
        return out


def short_name(name: str) -> str:
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", name):
        return name.replace(".", "-")
    return name.split(".")[0]


def role_rows(vc: str, am: dict, matrix: Matrix, cond: bool) -> tuple[list[dict], dict[str, dict]]:
    """am = {'roles': [{name, id, system, privileges[]}], 'valid': set(priv ids), 'perms': [{principal, group, role_id, propagate, entity}]}"""
    rows: list[dict] = []
    details: dict[str, dict] = {}
    valid = am["valid"]
    by_name = {r["name"]: r for r in am["roles"]}
    prefix = f"{short_name(vc)}_Role_"
    managed: set[str] = set()

    root_ref = am.get("root_ref", "Root")

    def items(asg: list[dict]) -> list[dict]:
        return [{"principal": a["principal"], "group": a["group"], "entity": a["entity"],
                 "entity_ref": a.get("entity_ref", a["entity"]), "propagate": a["propagate"],
                 "root": a.get("entity_ref", a["entity"]) == root_ref} for a in asg]

    def assigns(role_id) -> list[dict]:
        if role_id is None:
            return []
        return [p for p in am["perms"] if p["role_id"] == role_id]

    def fmt(a: dict) -> str:
        s = f"{a['principal']} @ {a['entity']}"
        if a["propagate"]:
            s += " (propagated)"
        if not a["group"]:
            s += " [user]"
        return s

    for i, rn in enumerate(matrix.roles):
        name = prefix + re.sub(r"\s", "", rn)
        managed.add(name)
        target = matrix.target_ids(i, cond)
        want = {t for t in target if t in valid}
        unknown = sorted(t for t in target if t not in valid)
        role = by_name.get(name)
        have = list(role["privileges"]) if role else []
        have_set = set(have)
        missing = sorted(want - have_set)
        extra = sorted(h for h in have_set if h not in want and not h.startswith("System."))
        if not role:
            status = "MISSING"
        elif missing or extra:
            status = "DIFFERENT"
        else:
            status = "OK"
        asg = assigns(role["id"] if role else None)
        rows.append({"vcenter": vc, "role": name, "type": "Matrix", "status": status,
                     "assignments": "; ".join(fmt(a) for a in asg),
                     "priv_have": len(have), "priv_want": len(want), "missing": len(missing), "extra": len(extra)})
        details[f"{vc}|{name}"] = {"vcenter": vc, "role": name, "status": status,
                                   "assignments": [fmt(a) for a in asg], "assign_items": items(asg),
                                   "missing": missing, "extra": extra, "unknown": unknown,
                                   "_role_id": role["id"] if role else None, "_want": sorted(want), "_have": have}
    for r in sorted(am["roles"], key=lambda x: x["name"].lower()):
        if r["name"] in managed:
            continue
        asg = assigns(r["id"])
        rows.append({"vcenter": vc, "role": r["name"], "type": "System" if r["system"] else "Other",
                     "status": "EXISTING", "assignments": "; ".join(fmt(a) for a in asg),
                     "priv_have": len(r["privileges"]), "priv_want": None, "missing": None, "extra": None})
        details[f"{vc}|{r['name']}"] = {"vcenter": vc, "role": r["name"], "status": "EXISTING",
                                        "assignments": [fmt(a) for a in asg], "assign_items": items(asg),
                                        "privileges": sorted(r["privileges"]), "_role_id": r["id"]}
    return rows, details


# ---------------------------------------------------------------- Rollen: Aenderungen
def role_target(detail: dict) -> tuple[str, list[str]]:
    """('create'|'update', privilege-Liste) fuer eine Matrix-Rolle. Bei update bleiben System.*-Rechte erhalten."""
    want = list(detail["_want"])
    if detail["_role_id"] is None:
        return "create", want
    sysp = [h for h in detail["_have"] if h.startswith("System.")]
    return "update", sorted(set(want) | set(sysp))


def assign_plan(vc: str, am: dict, role_name: str, principal: str, propagate: bool) -> dict:
    """Plan fuer 'Gruppe am Root zuweisen' auf einem vCenter. action: skip | new | same | replace"""
    role = next((r for r in am["roles"] if r["name"] == role_name), None)
    item = {"vc": vc, "role": role_name, "role_id": None, "action": "skip", "old_role": None}
    if not role:
        return item
    item["role_id"] = role["id"]
    root_ref = am.get("root_ref", "Root")
    old = [p for p in am["perms"] if p["principal"] == principal and p.get("entity_ref", p["entity"]) == root_ref]
    if not old:
        item["action"] = "new"
    elif old[0]["role_id"] == role["id"] and old[0]["propagate"] == propagate:
        item["action"] = "same"
    else:
        item["action"] = "replace"
        item["old_role"] = next((r["name"] for r in am["roles"] if r["id"] == old[0]["role_id"]), str(old[0]["role_id"]))
    return item


# ---------------------------------------------------------------- Deployment
def deploy_check(req: dict, ctx: dict, ratios: dict) -> dict:
    """Prueft eine Deployment-Anfrage. req: names, cluster, template, datastore, folder, cpu, ram, ht, off, oc.
    ctx: raw (Cluster-Rohdaten), existing (Liste vorhandener Namen), ds_free_gb, tpl_gb, drs, host (bei DRS aus)."""
    names = [n.strip() for n in req.get("names", []) if n and n.strip()]
    cpu, ram = int(req["cpu"]), int(req["ram"])
    problems: list[dict] = []
    warnings: list[dict] = []

    def P(code, **a):
        problems.append({"code": code, "args": a})

    def W(code, **a):
        warnings.append({"code": code, "args": a})

    if not names:
        P("no_names")
    for key, code in (("cluster", "no_cluster"), ("template", "no_template"), ("datastore", "no_datastore"), ("folder", "no_folder")):
        if not req.get(key):
            P(code)
    dups = sorted({n for n in names if names.count(n) > 1})
    if dups:
        P("dup_names", names=", ".join(dups))
    for n in names:
        if len(n) > 80:
            P("name_too_long", name=n)
        if any(c in n for c in "/\\%"):
            P("name_invalid", name=n)
    ex = [n for n in ctx.get("existing", [])]
    if ex:
        P("vm_exists", names=", ".join(ex))
    raw = ctx.get("raw")
    if raw and raw["act"] == 0:
        P("no_host")
    if raw and raw["act"] > 0:
        fit = hosts_fitting(raw, ram)
        if fit == 0:
            P("ram_gt_host", ram=ram, host=int(math.floor(raw["ram_max"])))
        elif fit == 1:
            W("only_one_host", ram=ram)
        hc = int(raw["thr_max"] if req.get("ht") else raw["cores_max"])
        if hc > 0 and cpu > hc:
            W("vcpu_gt_host", cpu=cpu, host=hc)
    if raw and not ctx.get("drs", True) and ctx.get("host"):
        W("drs_off", host=ctx["host"])
    wl = req.get("wl", "other")
    if req.get("cluster") and placement(req["cluster"], wl) == "avoid":
        W("placement_avoid", cluster=req["cluster"], kind=cluster_kind(req["cluster"]), wl=wl,
          suggest=", ".join(f"{x['vcenter']}/{x['cluster']}" for x in ctx.get("suggest", [])))
    if raw and is_mirror(raw["cluster"]) and len(rz_list(raw)) < 2:
        W("mirror_rz_missing")
    tpl, free, n = ctx.get("tpl_gb"), ctx.get("ds_free_gb"), len(names)
    if tpl and free is not None and n and free < tpl * n:
        W("ds_small", free=int(free), need=int(tpl * n), n=n, gb=int(tpl))
    sh = size_hint(cpu, float(ram))
    if sh["level"] != "ok":
        W("size", hint=sh["code"], vram=sh["vram"])
    if raw and n:
        rule = cap_rule(raw["vc"], raw["cluster"], ratios)
        calc = calc_cap(raw, rule, bool(req.get("ht")), bool(req.get("off", True)), float(req.get("oc", 1)))
        if cpu * n > calc["free_cpu"]:
            W("cap_cpu", need=cpu * n, free=int(calc["free_cpu"]))
        if ram * n > calc["free_ram"]:
            W("cap_ram", need=ram * n, free=int(calc["free_ram"]))
    elif not raw:
        W("cap_unknown")
    return {"problems": problems, "warnings": warnings, "count": len(names), "size": sh}
