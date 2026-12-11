"""API-Tests im Demo-Modus (kein vCenter/SCVMM/Hyper-V noetig)."""
import http.client
import json
import threading

import pytest

import server


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    app, args = server.build_app(["--demo", "--port", "0", "--host", "127.0.0.1", "--data", str(d)])
    s = server.make_server(app, args)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


class Cli:
    def __init__(self, port):
        self.port, self.cookie = port, ""

    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"X-Requested-With": "toolbox", "Content-Type": "application/json"}
        if self.cookie:
            h["Cookie"] = self.cookie
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        sc = r.getheader("Set-Cookie")
        if sc and "tb_session=" in sc and "Max-Age=0" not in sc:
            self.cookie = sc.split(";")[0]
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def get(self, p):
        return self.call("GET", p)

    def post(self, p, b=None):
        return self.call("POST", p, b or {})


@pytest.fixture()
def cli(srv):
    c = Cli(srv)
    st, _ = c.post("/api/login", {"username": "admin", "password": "x"})
    assert st == 200
    return c


def test_login_bad(srv):
    c = Cli(srv)
    st, d = c.post("/api/login", {"username": "bad", "password": "x"})
    assert st == 401 and d["error"] == "invalid_login"


def test_session_has_all_types(cli):
    st, d = cli.get("/api/session")
    assert st == 200
    by = {v["name"]: v for v in d["vcenters"]}
    assert {v["type"] for v in d["vcenters"]} == {"vcenter", "scvmm", "hv"}
    assert by["vc03.demo.local"]["status"] == "failed"
    assert by["vmm01.demo.local"]["status"] == "connected" and by["vmm01.demo.local"]["affinity"]
    assert not by["hvcl01.demo.local"]["affinity"]
    assert d["netbox"] is True


def test_capacity_all_types_and_reserve(cli):
    st, d = cli.get("/api/capacity?cpu=4&ram=16&count=1&reserve=0")
    assert st == 200
    types = {r["type"] for r in d["rows"]}
    assert types == {"vcenter", "scvmm", "hv"}
    _, d2 = cli.get("/api/capacity?cpu=4&ram=16&count=1&reserve=64")
    k = lambda rows: {(r["vcenter"], r["cluster"]): r for r in rows}
    a, b = k(d["rows"]), k(d2["rows"])
    key = ("vmm01.demo.local", "HV-PROD-STD-01")
    assert a[key] != b[key]


def test_vm_resize_offline_hv(cli):
    _, v = cli.get("/api/vms?q=hvcl")
    vm = next(x for x in v["vms"] if x["type"] == "hv" and x["power"] == "poweredOn" and x["tools"])
    st, chk = cli.post("/api/vm/check", {"vc": vm["vc"], "vm_id": vm["id"], "cpu": vm["cpu"], "ram": int(vm["ram_gb"])})
    assert st == 200 and chk["offline_only"] is True
    st, d = cli.post("/api/vm/resize", {"vc": vm["vc"], "vm_id": vm["id"], "cpu": vm["cpu"], "ram": int(vm["ram_gb"]), "mode": "online"})
    assert st == 422 and d["error"] == "change_required"
    st, d = cli.post("/api/vm/resize", {"vc": vm["vc"], "vm_id": vm["id"], "cpu": vm["cpu"], "ram": int(vm["ram_gb"]), "change": "CHG0001"})
    assert st == 200 and d.get("job")
    import time
    for _ in range(100):
        _, j = cli.get("/api/jobs?id=" + d["job"])
        if j["state"] != "running":
            break
        time.sleep(0.1)
    assert j["state"] == "done"
    assert [s["code"] for s in j["steps"]][:2] == ["shutdown_start", "shutdown_done"]


def test_roles_all_types(cli):
    st, d = cli.get("/api/roles?refresh=1")
    assert st == 200
    assert {r["type"] for r in d["rows"]} == {"vcenter", "scvmm", "hv"}
    sc = [r for r in d["rows"] if r["type"] == "scvmm" and r["kind"] == "Matrix" and r["status"] == "MISSING"]
    assert sc
    st, a = cli.post("/api/roles/apply", {"items": [{"vc": sc[0]["vcenter"], "role": sc[0]["role"]}], "change": "CHG1"})
    assert st == 200 and a["results"][0]["ok"], a
    # Mitglied hinzufuegen (Vorschau, dann echt)
    st, pv = cli.post("/api/roles/assign", {"vc": sc[0]["vcenter"], "role": sc[0]["role"], "principal": "DEMO\\x", "preview": True})
    assert st == 200 and pv["plan"]["action"] == "new"
    cli.get("/api/roles?refresh=1")
    st, pv = cli.post("/api/roles/assign", {"vc": sc[0]["vcenter"], "role": sc[0]["role"], "principal": "DEMO\\x", "change": "CHG1"})
    assert st == 200
    # Hyper-V-Gruppe
    hv = next(r for r in d["rows"] if r["type"] == "hv" and r["role"] == "Administrators" and r["vcenter"] == "hvcl01.demo.local")
    cli.get("/api/roles?refresh=1")
    st, pv = cli.post("/api/roles/assign", {"vc": hv["vcenter"], "role": hv["role"], "principal": "DEMO\\newadm", "change": "CHG1"})
    assert st == 200 and pv["plan"]["action"] == "new"
    _, d3 = cli.get("/api/roles?refresh=1")
    row = next(r for r in d3["rows"] if r["type"] == "hv" and r["role"] == "Administrators" and r["vcenter"] == "hvcl01.demo.local")
    assert "newadm" in row["assignments"]
    st, _ = cli.post("/api/roles/remove", {"vc": hv["vcenter"], "role": hv["role"], "principal": "DEMO\\newadm", "entity_ref": "hv:S-1-5-32-544", "change": "CHG1"})
    assert st == 200


def test_scvmm_profile_mismatch_not_fixed(cli):
    _, d = cli.get("/api/roles?refresh=1")
    mm = [r for r in d["rows"] if r["type"] == "scvmm" and r["status"] == "DIFFERENT" and r["profile_have"] != r["profile_want"]]
    if mm:
        st, a = cli.post("/api/roles/apply", {"items": [{"vc": mm[0]["vcenter"], "role": mm[0]["role"]}], "change": "CHG1"})
        assert a["results"][0]["ok"] is False


def test_deploy_hv_and_scvmm(cli):
    st, ov = cli.get("/api/deploy/overview")
    assert {v["type"] for v in ov["vcenters"]} == {"vcenter", "scvmm", "hv"}
    st, o = cli.get("/api/deploy/options?vc=hvcl01.demo.local&cluster=hvcl01-STD")
    assert st == 200 and o["templates"] and o["is_cluster"] is True
    req = {"vc": "hvcl01.demo.local", "cluster": "hvcl01-STD", "template": o["templates"][0], "datastore": o["datastores"][0]["name"],
           "names": ["demo-hv-new01"], "cpu": 2, "ram": 8, "ha": True, "network": "vSwitch-Prod"}
    st, chk = cli.post("/api/deploy/check", req)
    assert st == 200 and not any(p["code"] == "no_folder" for p in chk["problems"]), chk
    st, r = cli.post("/api/deploy/vm", dict(req, change="CHG2"))
    assert st == 200 and r["ok"]
    st, r = cli.post("/api/deploy/vm", dict(req, change="CHG2"))
    assert st == 409


def test_affinity(cli):
    st, c = cli.get("/api/aff/clusters")
    assert st == 200 and c["vcenters"][0]["vc"] == "vmm01.demo.local"
    cl = c["vcenters"][0]["clusters"][0]
    st, state = cli.get(f"/api/aff/state?vc=vmm01.demo.local&cluster={cl}")
    ids = [v["id"] for v in state["vms"][:3]]
    st, a = cli.post("/api/aff/apply", {"vc": "vmm01.demo.local", "cluster": cl, "vm_ids": ids, "mode": "separate", "name": "AS_Test", "change": "CHG3"})
    assert st == 200 and all(x["k"] == "VmAdded" for x in a["log"])
    # Gegenregel: zusammen-Regel auf VMs, die getrennt sind -> Konflikt
    st, chk = cli.post("/api/aff/check", {"vc": "vmm01.demo.local", "cluster": cl, "vm_ids": ids, "mode": "together"})
    assert chk["conflicts"]
    st, a = cli.post("/api/aff/apply", {"vc": "vmm01.demo.local", "cluster": cl, "vm_ids": ids, "mode": "together", "name": "R_T", "change": "CHG3"})
    assert st == 409 and a["error"] == "aff_conflict"
    st, a = cli.post("/api/aff/apply", {"vc": "hvcl01.demo.local", "cluster": "x", "vm_ids": ids, "mode": "separate", "name": "A", "change": "CHG3"})
    assert st == 404


def test_netbox_flow(cli):
    st, d = cli.post("/api/nb/test")
    assert st == 200 and d["version"]
    st, d = cli.post("/api/nb/load", {"input": "120 130 140 150", "mode": "vid"})
    assert st == 200
    ok = [r for r in d["rows"] if r["ok"]]
    assert {r["vid"] for r in ok} == {120, 130} and {m["code"] for m in d["messages"]} >= {"ipv6", "noprefix", "notenant"}
    rows = [{k: r[k] for k in ("tenant", "name", "vid", "prefix")} for r in ok]
    st, c = cli.post("/api/nb/check", {"vc": "vmm01.demo.local", "rows": rows})
    assert st == 200 and c["existing"] == []
    st, x = cli.post("/api/nb/create", {"vc": "vmm01.demo.local", "rows": rows, "uplinks": ["UPP1"]})
    assert st == 422
    st, x = cli.post("/api/nb/create", {"vc": "vmm01.demo.local", "rows": rows, "uplinks": ["UPP1"], "change": "CHG4"})
    assert st == 200 and [e["k"] for e in x["log"]].count("created") == 2
    st, c = cli.post("/api/nb/check", {"vc": "vmm01.demo.local", "rows": rows})
    assert len(c["existing"]) == 2
    st, bad = cli.post("/api/nb/check", {"vc": "vmm01.demo.local", "rows": [{"tenant": "a", "name": "b", "vid": 1, "prefix": "1.2.3.4/24; evil"}]})
    assert st == 400
    st, bad = cli.post("/api/nb/check", {"vc": "vc01.demo.local", "rows": rows})
    assert st == 404


def test_nodesetup(cli):
    body = {"vc": "vmm01.demo.local", "host": "hvn09.demo.local", "scvmm": "vmm01.demo.local", "source": "\\\\srv\\share",
            "options": {"hv_install": True, "features": "Hyper-V,Failover-Clustering"}}
    st, d = cli.post("/api/nodesetup", body)
    assert st == 422
    st, d = cli.post("/api/nodesetup", dict(body, change="CHG5"))
    assert st == 200
    import time
    for _ in range(100):
        _, j = cli.get("/api/jobs?id=" + d["job"])
        if j["state"] != "running":
            break
        time.sleep(0.1)
    assert j["state"] == "done" and any("Install" in x for x in j["lines"])
    st, d = cli.post("/api/nodesetup", dict(body, change="CHG5", host="x; calc"))
    assert st == 400
    st, d = cli.post("/api/nodesetup", dict(body, change="CHG5", vc="vc01.demo.local"))
    assert st == 404


def test_csrf_and_auth(srv):
    c = http.client.HTTPConnection("127.0.0.1", srv)
    c.request("POST", "/api/login", "{}", {"Content-Type": "application/json"})
    assert c.getresponse().status == 403
    st, _ = Cli(srv).get("/api/capacity")
    assert st == 401
