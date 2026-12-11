"""hyperv.py / psremote.py mit FakeRemote (kein WinRM): Antworten wie sie die ps/*.ps1-Skripte liefern sollen."""
import json

import pytest

import core
import hyperv
import psremote
from demo import AuthError, ConnError


class FakeRemote:
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def run(self, host, user, pwd, script, args):
        self.calls.append((host, user, script, args))
        r = self.replies[args["op"]]
        if isinstance(r, Exception):
            raise r
        return r

    def stream(self, host, user, pwd, script, args, on_line):
        self.calls.append((host, user, script, args))
        on_line("hello")


CAP = {"clusters": [{"name": "CL1-STD", "hosts": [{"name": "n1", "up": True, "cores": 32, "threads": 64, "ram_gb": 512},
                                                 {"name": "n2", "up": True, "cores": 32, "threads": 64, "ram_gb": 512},
                                                 {"name": "n3", "up": False, "cores": 32, "threads": 64, "ram_gb": 512}],
                     "cpu_all": 40, "ram_all": 300, "cpu_on": 30, "ram_on": 200, "vms_all": 10, "vms_on": 8}]}


def mk(kind, replies, **kw):
    s = psremote.PsSettings(**kw)
    b = hyperv.HyperVBackend(s, remote=FakeRemote(replies), sids=["S-1-5-32-544"])
    return b, b.remote


def test_scvmm_capacity_schema():
    b, r = mk("scvmm", {"info": {"version": "10.22"}, "capacity": CAP})
    c = b.login({"type": "scvmm", "name": "vmm1"}, "u", "p")
    raw = c.read_capacity()[0]
    assert raw["type"] == "scvmm" and raw["hosts"] == 3 and raw["act"] == 2
    assert raw["cores_tot"] == 64 and raw["ram_max"] == 512 and raw["host_rams"] == [512, 512]
    rows = core.cap_rows([raw], {}, False, True, 1.0, 4, 16, 1, "other", 32.0)
    assert rows and rows[0]["type"] == "scvmm"
    assert r.calls[0][0] == "vmm1" and r.calls[1][3]["vmm"] == "vmm1"


def test_hv_uses_gateway_and_nodes():
    b, r = mk("hv", {"info": {"nodes": ["n1", "n2"], "is_cluster": True, "version": "10.0"}, "list_vms": {"vms": [
        {"id": "n1|abc", "name": "vm1", "cpu": 2, "ram_gb": 4, "power": "poweredOn", "cluster": "CL", "hotadd_cpu": False,
         "hotadd_ram": False, "tools": True}]}}, gateway="vmm-gw")
    c = b.login({"type": "hv", "name": "cl1"}, "u", "p")
    assert c.nodes == ["n1", "n2"] and r.calls[0][0] == "vmm-gw"
    vms = c.list_vms("vm")
    assert vms[0]["id"] == "cl1:n1|abc" and vms[0]["type"] == "hv"
    r.replies["power_state"] = {"power": "poweredOff"}
    assert c.power_state(vms[0]["id"]) == "poweredOff"
    assert r.calls[-1][3]["id"] == "n1|abc" and r.calls[-1][3]["nodes"] == ["n1", "n2"]


def test_service_account_overrides_user():
    b, r = mk("scvmm", {"info": {"version": "1"}}, user="svc@d", password="pw")
    b.login({"type": "scvmm", "name": "v"}, "alice", "x")
    assert r.calls[0][1] == "svc@d"


def test_errors_mapped():
    b, _ = mk("scvmm", {"info": psremote.PsAuthError("401")})
    with pytest.raises(AuthError):
        b.login({"type": "scvmm", "name": "v"}, "u", "p")
    b, _ = mk("scvmm", {"info": psremote.PsError("timeout")})
    with pytest.raises(ConnError):
        b.login({"type": "scvmm", "name": "v"}, "u", "p")


def test_node_setup_streams():
    b, r = mk("scvmm", {"info": {"version": "1"}})
    c = b.login({"type": "scvmm", "name": "v"}, "u", "p")
    got = []
    c.node_setup("h1", "v", "\\\\s\\x", {"hv_install": True}, got.append)
    assert got == ["hello"] and r.calls[-1][2] == "nodesetup"


def test_build_and_parse():
    sc = psremote.build_script("scvmm", {"op": "x", "q": "it's ä"})
    assert sc.startswith("$JsonText = '") and "it''s \\u00e4" in sc and "ä" not in sc.split("\n", 1)[0]
    assert psremote.parse_output(["noise", json.dumps({"a": 1})]) == {"a": 1}
    with pytest.raises(psremote.PsError):
        psremote.parse_output([json.dumps({"__error": "boom"})])
    with pytest.raises(psremote.PsError):
        psremote.parse_output([])
