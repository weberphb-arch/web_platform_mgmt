import json
import threading

import pytest

import core
import server
from test_api import Cli

MENU = {"show_placeholders": True, "tree": [
    {"id": "A", "page": "roles", "children": [{"id": "A1", "page": "cap"}, {"id": "A2"}]},
    {"id": "B", "groups": ["Billing"], "children": [{"id": "B1", "page": "deploy"}, {"id": "B2"}]},
    {"id": "C", "groups": ["x"], "children": []}]}


def ids(t):
    return [(n["id"], ids(n["children"])) for n in t]


def test_filter_groups_and_inheritance():
    t, pages = core.menu_filter(MENU, ["DOM\\Users"])
    assert ids(t) == [("A", [("A1", []), ("A2", [])])] and pages == {"roles", "cap"}
    t, pages = core.menu_filter(MENU, ["dom\\billing", "x@d"])
    assert [n["id"] for n in t] == ["A", "B", "C"] and "deploy" in pages
    t, _ = core.menu_filter(dict(MENU, show_placeholders=False), [])
    assert ids(t) == [("A", [("A1", [])])]


def test_needs_caps_page_only():
    m = {"show_placeholders": True, "tree": [{"id": "P", "page": "roles", "needs": "roles", "children": [{"id": "K", "page": "cap", "needs": "view"}]},
                                              {"id": "Bill", "needs": "billing", "children": [{"id": "B1", "needs": "billing"}]}]}
    t, pages = core.menu_filter(m, [], {"view"})
    assert ids(t) == [("P", [("K", [])])] and t[0]["page"] is None and pages == {"cap"}
    t, pages = core.menu_filter(m, [], {"view", "roles", "billing"})
    assert [n["id"] for n in t] == ["P", "Bill"] and pages == {"roles", "cap"}


def test_default_menu_and_rights_files():
    m = json.load(open(core.os.path.join(core.HERE, "menu.json"), encoding="utf-8"))
    r = json.load(open(core.os.path.join(core.HERE, "rights.json"), encoding="utf-8"))
    allc = {"view", "resize", "deploy", "roles", "affinity", "network", "hostsetup", "hostupdate", "billing"}
    t, pages = core.menu_filter(m, [], allc)
    assert pages == set(server.PAGE_KEYS) and "Billing" in [n["id"] for n in t]
    t, pages = core.menu_filter(m, [], {"view"})
    assert pages == {"cap", "upd"} and "Billing" not in [n["id"] for n in t]
    assert set(r["scvmm"]["Administrator"]) == allc


def test_caps_and_os_kind():
    r = json.load(open(core.os.path.join(core.HERE, "rights.json"), encoding="utf-8"))
    roles = [{"name": "a", "profile": "ReadOnlyAdmin", "members": ["DOM\\ro-team"]}, {"name": "b", "profile": "DelegatedAdmin", "members": ["DOM\\ops"]}]
    assert core.caps_scvmm(roles, "DOM\\bob", ["Domain Users"], r) == {"view"}
    assert core.caps_scvmm(roles, "DOM\\bob", ["ops", "ro-team"], r) >= {"view", "resize", "deploy", "affinity"}
    assert "roles" not in core.caps_scvmm(roles, "bob", ["ops"], r)
    g = [{"sid": "S-1-5-32-544", "nodes": {"n1": ["DOM\\admins"], "n2": ["DOM\\admins"]}}, {"sid": "S-1-5-32-578", "nodes": {"n1": ["bob"]}}]
    assert core.caps_hv(g, "DOM\\bob", [], r) == {"view", "resize", "deploy"}
    assert "hostsetup" in core.caps_hv(g, "x", ["admins"], r)
    assert core.os_kind({"guest_os": "Microsoft Windows 11 (64-bit)"}, r) == "client"
    assert core.os_kind({"guest_os": "windows2019srv_64Guest"}, r) == "server"
    assert core.os_kind({"guest_os": "", "name": "vdi-17"}, r) == "client" and core.os_kind({"name": "sql01"}, r) == "server"


@pytest.fixture(scope="module")
def port(tmp_path_factory):
    d = tmp_path_factory.mktemp("d")
    mp = d / "menu.json"
    mp.write_text(json.dumps({"show_placeholders": False, "tree": [
        {"id": "Res", "page": "cap"}, {"id": "Dep", "page": "deploy", "groups": ["Toolbox-Billing"]}]}))
    app, args = server.build_app(["--demo", "--port", "0", "--host", "127.0.0.1", "--data", str(d), "--menu", str(mp)])
    s = server.make_server(app, args)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


def test_api_menu_and_platform_rights(port):
    full, ro, dep = Cli(port), Cli(port), Cli(port)
    for c, u in ((full, "admin"), (ro, "ro"), (dep, "dep")):
        assert c.post("/api/login", {"username": u, "password": "x"})[0] == 200
    _, sf = full.get("/api/session")
    _, sr = ro.get("/api/session")
    assert [n["id"] for n in sf["menu"]] == ["Res", "Dep"] and [n["id"] for n in sr["menu"]] == ["Res"]
    assert "deploy" in sf["caps"] and sr["caps"] == ["view"]
    assert full.get("/api/deploy/overview")[0] == 200
    st, d = ro.get("/api/deploy/overview")
    assert st == 403 and d["error"] == "forbidden_page"
    assert ro.get("/api/capacity")[0] == 200
    assert ro.get("/api/roles")[0] == 403
    assert ro.post("/api/deploy/vm", {"vc": "x"})[0] == 403


def test_write_needs_platform_right_and_scope(tmp_path):
    app, args = server.build_app(["--demo", "--port", "0", "--host", "127.0.0.1", "--data", str(tmp_path)])
    s = server.make_server(app, args)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        dep, ro = Cli(s.server_address[1]), Cli(s.server_address[1])
        dep.post("/api/login", {"username": "dep", "password": "x"}); ro.post("/api/login", {"username": "ro", "password": "x"})
        ids_dep = [n["id"] for n in dep.get("/api/session")[1]["menu"]]
        assert "VirtualServerDeployment" in str(ids_dep) or "VirtualServers" in ids_dep
        assert dep.get("/api/session")[1]["menu"] and dep.post("/api/nodesetup", {})[0] == 403             # Seite ns nicht erlaubt
        _, v = dep.get("/api/vms?q=app")
        vm = next(x for x in v["vms"] if x["type"] == "vcenter")
        body = {"vc": vm["vc"], "vm_id": vm["id"], "cpu": vm["cpu"], "ram": int(vm["ram_gb"]), "mode": "offline", "change": "C1"}
        assert ro.post("/api/vm/resize", body)[1].get("error") in ("forbidden_page", "no_platform_right")
        st, e = dep.post("/api/roles/remove", {"vc": vm["vc"], "role": "x", "principal": "a", "entity_ref": "e", "change": "C1"})
        assert st == 403 and e["error"] in ("forbidden_page", "no_platform_right")
        st, e = dep.post("/api/nodesetup", {"vc": "vmm01.demo.local", "host": "h", "options": {"restart": True}, "change": "C1"})
        assert st == 403
        _, dsk = dep.get("/api/vms?q=app&scope=desktop")
        _, srv = dep.get("/api/vms?q=app&scope=server")
        assert dsk["vms"] and srv["vms"] and {x["os_kind"] for x in dsk["vms"]} == {"client"} and {x["os_kind"] for x in srv["vms"]} == {"server"}
    finally:
        s.shutdown()
