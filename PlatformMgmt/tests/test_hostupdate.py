"""Rolling Host-Update: Ablaufsteuerung gegen die simulierte Demo-Verbindung (virtuelle Zeit) + API."""
import time

import demo
import hostupdate as HU
from tests.test_api import Cli, srv  # noqa: F401


class Rec:
    """Zeichnet Operationen auf, kann einzelne Operationen manipulieren."""

    def __init__(self, nodes, over=None):
        self.c = demo.DemoPsConn("hv", "hvcl01.demo.local", "u")
        self.nodes, self.ops, self.over = nodes, [], over or {}
        self.kind = "hv"

    def hu(self, op, cluster, nodes, **kw):
        self.ops.append((op, str(kw.get("node", "")), kw))
        if op in self.over:
            r = self.over[op](kw)
            if r is not None:
                return r
        return self.c.hu(op, cluster, nodes, **kw)


def run(conn, hosts, dry=False, cancel=None, wait=2, dummy="dummy1"):
    vt = HU.VirtualTime()
    lines = []
    p = HU.Params(hosts=hosts, dummy_vm=dummy, dummy_ping="dummy1", wait_min=wait, dry_run=dry)
    u = HU.HostUpdater(conn, "cl1", conn.nodes, p, lines.append, {"poll": 1, "ping_interval": 10}, sleep=vt.sleep, clock=vt.clock,
                       cancelled=cancel or (lambda: False))
    return u.run(), lines, u


def names(conn, op):
    return [n for o, n, _ in conn.ops if o == op]


def test_full_run_order_and_dummy():
    c = Rec(["n1", "n2", "n3"])
    rc, lines, u = run(c, ["n1", "n2"])
    assert rc == 0 and "Alle Hosts aktualisiert." in lines
    assert names(c, "drain") == ["n1", "n2"] and names(c, "resume") == ["n1", "n2"] and names(c, "move_vm") == ["n1", "n2"]
    ops = [o for o, n, _ in c.ops]
    first = ops.index("resume")
    assert ops.index("drain") < ops.index("install_start") < ops.index("reboot") < ops.index("check") < first < ops.index("move_vm")
    assert ops.index("move_vm") < ops.index("ping")                     # erst Dummy-VM zurueck, dann Beobachtung
    assert ops.index("resume", first + 1) > ops.index("ping")           # 2. Host erst nach der Beobachtung des 1.
    assert sum(1 for o in ops if o == "ping") >= 2 * 10                 # 2 min / 10 s je Host
    assert c.c._hu["cl1"]["dummy"] == "n2" and u.in_maint is None


def test_dry_run_changes_nothing():
    c = Rec(["n1", "n2", "n3"])
    rc, lines, _ = run(c, ["n1"], dry=True)
    assert rc == 0 and not ({"drain", "install_start", "reboot", "resume", "move_vm"} & {o for o, _, _ in c.ops})
    assert any("ausstehend" in l for l in lines)


def test_service_failure_keeps_host_in_maintenance_and_stops():
    c = Rec(["n1", "nfail2", "n3"])
    rc, lines, u = run(c, ["n1", "nfail2", "n3"][:2])
    assert rc == 1 and u.in_maint == "nfail2"
    assert any("Dienst vmms ist Stopped" in l for l in lines) and any("bleibt im Wartungsmodus" in l for l in lines)
    assert names(c, "resume") == ["n1"] and "n3" not in names(c, "drain")      # nfail2 NICHT aus der Wartung genommen
    assert c.c._hu["cl1"]["nodes"]["nfail2"]["state"] == "Paused"


def test_ping_loss_during_soak_stops():
    calls = {"n": 0}

    def ping(kw):
        calls["n"] += 1
        return {"ok": calls["n"] < 5}

    c = Rec(["n1", "n2", "n3"], {"ping": ping})
    rc, lines, u = run(c, ["n1", "n2"])
    assert rc == 1 and any("antwortet nicht mehr auf Ping" in l for l in lines)
    assert names(c, "drain") == ["n1"] and u.in_maint is None and any("Kein Host ist im Wartungsmodus" in l for l in lines)


def test_install_failure_stops():
    c = Rec(["n1", "n2", "n3"], {"install_status": lambda kw: {"done": True, "installed": [], "failed": ["KB1 (Code 4)"], "reboot": False, "pending": 1}})
    rc, lines, u = run(c, ["n1"])
    assert rc == 1 and u.in_maint == "n1" and "reboot" not in [o for o, _, _ in c.ops] and any("FEHLER: KB1" in l for l in lines)


def test_preflight_problems():
    c = Rec(["n1", "n2", "n3"])
    rc, lines, _ = run(c, ["n1", "n2", "n3"], dummy="missing")
    assert rc == 1 and any("Mindestens ein Knoten" in l for l in lines) and any("Dummy-VM 'missing' nicht gefunden" in l for l in lines)
    assert "drain" not in [o for o, _, _ in c.ops]
    c2 = Rec(["n1", "n2"], {"preflight": lambda kw: {"nodes": [{"name": "n1", "state": "Down"}, {"name": "n2", "state": "Up"}], "dummy": {"found": True, "state": "Running", "node": "n2"},
                                                     "ping": False, "services": {"n1": {"vmms": "Stopped"}}}})
    rc, lines, _ = run(c2, ["n1"])
    assert rc == 1 and sum(l.startswith("PROBLEM") for l in lines) == 3


def test_cancel_between_steps():
    c = Rec(["n1", "n2", "n3"])
    rc, lines, u = run(c, ["n1", "n2"], cancel=lambda: any(o == "drain" for o, _, _ in c.ops))
    assert rc == 1 and any(l.startswith("ABGEBROCHEN") for l in lines) and u.in_maint == "n1" and any("bleibt im Wartungsmodus" in l for l in lines)


def test_timeout_message():
    c = Rec(["n1", "n2", "n3"], {"drain_status": lambda kw: {"state": "Paused", "drain": "InProgress", "vms": 3}})
    rc, lines, _ = run(c, ["n1"])
    assert rc == 1 and any("Zeitueberschreitung" in l and "Drain" in l for l in lines)


# ---------------------------------------------------------------- API (Demo)
def login(port, user="admin"):
    c = Cli(port)
    assert c.call("POST", "/api/login", {"username": user, "password": "x"})[0] == 200
    return c


def follow(c, job):
    for _ in range(400):
        st, j = c.call("GET", "/api/jobs?id=" + job)
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_api_hostupdate(srv):  # noqa: F811
    c = login(srv)
    st, d = c.call("GET", "/api/hostupdate/clusters")
    assert st == 200 and d["clusters"]
    cl = next(x for x in d["clusters"] if x["cluster"] == "hvcl01-STD")
    body = {"vc": cl["vc"], "cluster": cl["cluster"], "hosts": cl["nodes"][:2], "dummy_vm": "dummy1", "dummy_ping": "dummy1", "wait_min": 2, "dry_run": True}
    st, r = c.call("POST", "/api/hostupdate", body)
    assert st == 200
    j = follow(c, r["job"])
    assert j["state"] == "done" and any("Probelauf beendet" in x for x in j["lines"])
    body["dry_run"] = False
    assert c.call("POST", "/api/hostupdate", body)[1]["error"] == "change_required"
    body["change"] = "CHG1"
    st, r = c.call("POST", "/api/hostupdate", body)
    j = follow(c, r["job"])
    assert j["state"] == "done" and "Alle Hosts aktualisiert." in j["lines"]
    assert c.call("POST", "/api/hostupdate", dict(body, hosts=["nope"]))[1]["error"] == "hu_bad_hosts"
    assert c.call("POST", "/api/hostupdate", dict(body, dummy_vm="a;b"))[1]["error"] == "hu_bad_dummy"
    assert c.call("POST", "/api/hostupdate", dict(body, vc="nope"))[0] == 404
    assert c.call("POST", "/api/hostupdate/cancel", {"job": "x"})[0] == 404


def test_api_hostupdate_needs_right(srv):  # noqa: F811
    c = login(srv, "ro")
    st, d = c.call("POST", "/api/hostupdate", {"vc": "hvcl01.demo.local", "cluster": "x", "hosts": ["a"], "dummy_vm": "d"})
    assert st == 403 and d["error"] in ("forbidden_page", "no_platform_right")
    assert Cli(srv).call("POST", "/api/hostupdate", {})[0] == 401
