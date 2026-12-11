"""Rolling Host-/Cluster-Update (Hyper-V-Cluster, SCVMM-Cluster).

Je Host nacheinander:
  1. VMs wegmigrieren (Drain) und Host in Wartung
  2. Treiber, dann Betriebssystem-Updates per Windows Update einspielen (Neustart, falls noetig; bis nichts mehr aussteht)
  3. Pruefen: Hypervisor-Dienste laufen, Knotenstatus, keine kritischen Cluster-Ereignisse
  4. Wartung beenden, Dummy-VM (hoert nur auf Ping) auf den Host zurueckmigrieren
  5. 'wait_min' Minuten Ping auf die Dummy-VM + Dienste/Knoten beobachten, erst dann der naechste Host
Jeder Fehler (und jeder Abbruch durch den Benutzer) beendet den Lauf. Ein Host, der gerade in Wartung ist, BLEIBT in Wartung.
Firmware wird NICHT automatisch eingespielt (siehe README); sie erscheint in der Update-Uebersicht.

Die Schritte laufen hier in Python; jeder PowerShell-Aufruf (conn.hu(op, ...)) ist kurz. Zeit und Warten sind austauschbar
(sleep/clock), damit Tests und Demo ohne echte Wartezeit laufen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

DEFAULTS = {
    "services": {"hv": ["vmms", "vmcompute", "clussvc"], "scvmm": ["vmms", "vmcompute", "clussvc", "scvmmagent"]},
    "wait_min": 10, "ping_interval": 10, "ping_fail_limit": 3, "poll": 15,
    "drain_timeout_min": 90, "install_timeout_min": 180, "install_rounds": 3, "reboot_timeout_min": 45, "check_timeout_min": 15,
    "move_timeout_min": 15, "resume_timeout_min": 10,
}


class HostUpdateError(Exception):
    pass


class Cancelled(HostUpdateError):
    pass


class VirtualTime:
    """Ersatzuhr fuer Tests/Demo: sleep() schiebt die Zeit vor, ohne zu warten."""

    def __init__(self):
        self.t = 0.0

    def sleep(self, s: float) -> None:
        self.t += max(float(s), 0.001)

    def clock(self) -> float:
        return self.t


@dataclass
class Params:
    hosts: list[str]
    dummy_vm: str
    dummy_ping: str
    wait_min: int = 10
    dry_run: bool = True
    services: list[str] = field(default_factory=list)


def short(n: str) -> str:
    return str(n).split(".")[0].lower()


class HostUpdater:
    def __init__(self, conn, cluster: str, cl_nodes: list[str], p: Params, on_line: Callable[[str], None], cfg: dict | None = None,
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None,
                 cancelled: Callable[[], bool] = lambda: False):
        import time
        self.conn, self.cluster, self.nodes, self.p = conn, cluster, list(cl_nodes), p
        self.say = on_line
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self.sleep = sleep or time.sleep
        self.clock = clock or time.monotonic
        self.cancelled = cancelled
        self.services = p.services or list(self.cfg["services"].get(conn.kind, self.cfg["services"]["hv"]))
        self.in_maint: str | None = None
        self.step = ""

    # ---- Helfer
    def hu(self, op: str, **kw) -> Any:
        return self.conn.hu(op, self.cluster, self.nodes, **kw)

    def _check_cancel(self) -> None:
        if self.cancelled():
            raise Cancelled("Abbruch durch den Benutzer")

    def wait_for(self, what: str, fn: Callable[[], Any], timeout_min: float, poll: float | None = None) -> Any:
        """Ruft fn() bis es etwas Wahres liefert; sonst Timeout."""
        end = self.clock() + timeout_min * 60
        poll = self.cfg["poll"] if poll is None else poll
        while True:
            self._check_cancel()
            r = fn()
            if r:
                return r
            if self.clock() >= end:
                raise HostUpdateError(f"Zeitueberschreitung ({timeout_min:g} min): {what}")
            self.sleep(poll)

    def n(self, name: str) -> str:
        """Knotenname wie im Cluster (Kurzname)."""
        return short(name)

    # ---- Vorpruefung
    def preflight(self) -> dict:
        self.step = "preflight"
        p = self.p
        r = self.hu("preflight", hosts=p.hosts, dummy=p.dummy_vm, ping=p.dummy_ping, services=self.services)
        problems: list[str] = []
        states = {short(x["name"]): x["state"] for x in r["nodes"]}
        for h in p.hosts:
            if short(h) not in states:
                problems.append(f"{h}: kein Knoten von {self.cluster}")
        for n, s in states.items():
            if s != "Up":
                problems.append(f"Knoten {n} ist nicht 'Up' ({s}) - zuerst klaeren")
        if len(p.hosts) >= len(states) and states:
            problems.append("Mindestens ein Knoten muss ohne Update bleiben (Drain braucht ein Ziel)")
        if not r["dummy"].get("found"):
            problems.append(f"Dummy-VM '{p.dummy_vm}' nicht gefunden")
        elif r["dummy"].get("state") not in ("Running", "Online"):
            problems.append(f"Dummy-VM '{p.dummy_vm}' laeuft nicht ({r['dummy'].get('state')})")
        if not r.get("ping"):
            problems.append(f"Ping auf '{p.dummy_ping}' schlaegt fehl (vor dem Start muss die Dummy-VM antworten)")
        for h in p.hosts:
            st = (r.get("services") or {}).get(short(h)) or {}
            bad = [f"{k}={v}" for k, v in st.items() if v != "Running"]
            if bad:
                problems.append(f"{h}: Dienste vor dem Start nicht in Ordnung: {', '.join(bad)}")
        self.say(f"Cluster {self.cluster}: Knoten " + ", ".join(f"{n}={s}" for n, s in states.items()))
        self.say(f"Dummy-VM {p.dummy_vm}: {r['dummy'].get('state', '?')} auf {r['dummy'].get('node', '?')}, Ping {'ok' if r.get('ping') else 'FEHLER'}")
        self.say("Dienste je Host: " + ", ".join(self.services))
        for pr in problems:
            self.say(f"PROBLEM: {pr}")
        if problems:
            raise HostUpdateError(f"{len(problems)} Problem(e) in der Vorpruefung")
        return r

    def pending_report(self) -> None:
        for h in self.p.hosts:
            r = self.hu("pending", node=h)
            self.say(f"  {h}: ausstehend Treiber={r.get('driver', 0)}, OS={r.get('os', 0)}")

    # ---- Ein Host
    def update_host(self, host: str, idx: int, total: int) -> None:
        p, cfg = self.p, self.cfg
        node = host
        self.say(f">>> Host {host} ({idx}/{total})")
        # 1. Drain + Wartung
        self.step = f"{host}: Drain"
        self.say("    VMs wegmigrieren, Wartungsmodus ...")
        self.hu("drain", node=node)
        self.in_maint = host
        self.wait_for(f"Drain {host}", lambda: (lambda s: s["state"] == "Paused" and int(s["vms"]) == 0)(self.hu("drain_status", node=node)),
                      cfg["drain_timeout_min"])
        self.say("    OK: keine VMs mehr auf dem Host, Knoten pausiert")
        # 2. Updates (Treiber, dann OS), ggf. mehrfach mit Neustart
        for rnd in range(1, int(cfg["install_rounds"]) + 1):
            self.step = f"{host}: Updates Runde {rnd}"
            self._check_cancel()
            self.say(f"    Updates einspielen (Runde {rnd}): Treiber, danach Betriebssystem ...")
            self.hu("install_start", node=node)
            res = self.wait_for(f"Installation {host}", lambda: (lambda s: s if s.get("done") else None)(self.hu("install_status", node=node)),
                                cfg["install_timeout_min"])
            for t in res.get("installed", []):
                self.say(f"      installiert: {t}")
            if res.get("failed"):
                for t in res["failed"]:
                    self.say(f"      FEHLER: {t}")
                raise HostUpdateError(f"{host}: {len(res['failed'])} Update(s) fehlgeschlagen")
            if res.get("reboot"):
                self.reboot(host)
            if int(res.get("pending", 0)) == 0 and not res.get("reboot"):
                break
            if int(res.get("pending", 0)) == 0:
                # nach dem Neustart noch einmal suchen
                chk = self.hu("pending", node=node)
                if int(chk.get("driver", 0)) + int(chk.get("os", 0)) == 0:
                    break
        else:
            chk = self.hu("pending", node=node)
            if int(chk.get("driver", 0)) + int(chk.get("os", 0)) > 0:
                raise HostUpdateError(f"{host}: nach {cfg['install_rounds']} Runden stehen noch Updates aus")
        self.say("    OK: keine Updates mehr ausstehend")
        # 3. Pruefen
        self.step = f"{host}: Pruefung"
        self.verify(host, "nach Updates", allow_paused=True)
        # 4. Wartung beenden, Dummy-VM zurueck
        self.step = f"{host}: Wartung beenden"
        self.hu("resume", node=node)
        self.wait_for(f"Knoten {host} wieder Up", lambda: self.hu("drain_status", node=node)["state"] == "Up", cfg["resume_timeout_min"])
        self.in_maint = None
        self.say("    Wartungsmodus beendet, Knoten Up")
        self.step = f"{host}: Dummy-VM"
        self.say(f"    Dummy-VM {p.dummy_vm} auf den Host migrieren ...")
        self.hu("move_vm", vm=p.dummy_vm, node=node)
        self.wait_for("Dummy-VM auf dem Host", lambda: (lambda s: short(s.get("node", "")) == short(node) and s.get("state") in ("Running", "Online"))(
            self.hu("vm_status", vm=p.dummy_vm)), cfg["move_timeout_min"], poll=5)
        self.say(f"    OK: {p.dummy_vm} laeuft auf {host}")
        # 5. Beobachtung
        self.step = f"{host}: Beobachtung"
        self.soak(host)
        self.say(f"<<< Host {host} fertig")

    def reboot(self, host: str) -> None:
        self.step = f"{host}: Neustart"
        self.say("    Neustart ...")
        before = self.hu("boot_time", node=host).get("boot", "")
        self.hu("reboot", node=host)
        r = self.wait_for(f"Neustart {host}", lambda: (lambda s: s if s.get("up") and s.get("boot") != before else None)(self.hu("node_up", node=host)),
                          self.cfg["reboot_timeout_min"])
        self.since = r.get("boot", "")
        self.say("    OK: Host wieder erreichbar")

    def verify(self, host: str, when: str, allow_paused: bool = False) -> None:
        """Hypervisor-Dienste, Knotenstatus, Cluster-Ereignisse. Dienste brauchen nach dem Boot etwas Zeit -> wiederholen."""
        last: dict = {}

        def ok():
            nonlocal last
            last = self.hu("check", node=host, services=self.services, since=getattr(self, "since", ""))
            bad = [f"{k}={v}" for k, v in last["services"].items() if v != "Running"]
            states = ("Up", "Paused") if allow_paused else ("Up",)
            return not bad and last.get("node_state") in states and last.get("health", True)

        try:
            self.wait_for(f"Pruefung {host}", ok, self.cfg["check_timeout_min"], poll=self.cfg["poll"])
        except HostUpdateError:
            for k, v in last.get("services", {}).items():
                if v != "Running":
                    self.say(f"    FEHLER: Dienst {k} ist {v}")
            if last.get("node_state") not in ("Up", "Paused"):
                self.say(f"    FEHLER: Knotenstatus {last.get('node_state')}")
            if last.get("health") is False:
                self.say("    FEHLER: SCVMM meldet den Host nicht als 'Responding'")
            raise HostUpdateError(f"{host}: Pruefung {when} nicht bestanden")
        if int(last.get("critical", 0)) > 0:
            for m in last.get("samples", []):
                self.say(f"    Cluster-Ereignis: {m}")
            raise HostUpdateError(f"{host}: {last['critical']} kritische Cluster-Ereignis(se) im Log")
        for m in last.get("samples", [])[:3]:
            self.say(f"    Hinweis (Cluster-Fehlerereignis): {m}")
        self.say(f"    OK: Dienste ({', '.join(self.services)}) laufen, Knoten {last.get('node_state')}")

    def soak(self, host: str) -> None:
        cfg, p = self.cfg, self.p
        end = self.clock() + p.wait_min * 60
        fails = 0
        n = 0
        self.say(f"    Beobachtung {p.wait_min} min: Ping auf {p.dummy_ping}, Dienste, Knotenstatus")
        while self.clock() < end:
            self._check_cancel()
            ok = bool(self.hu("ping", target=p.dummy_ping).get("ok"))
            fails = 0 if ok else fails + 1
            if fails > int(cfg["ping_fail_limit"]) - 1 and not ok:
                raise HostUpdateError(f"{host}: Dummy-VM antwortet nicht mehr auf Ping ({fails}x hintereinander)")
            n += 1
            if n % 6 == 0:                                   # etwa jede Minute auch Dienste/Knoten
                self.verify(host, "waehrend der Beobachtung")
            self.sleep(cfg["ping_interval"])
        self.verify(host, "am Ende der Beobachtung")
        self.say(f"    OK: {p.wait_min} min ohne Fehler")

    # ---- Gesamtlauf
    def run(self) -> int:
        """0 = ok, 1 = Fehler/Abbruch. Gibt Zeilen ueber 'on_line' aus."""
        p = self.p
        try:
            self.say(f"{'PROBELAUF (nichts wird geaendert)' if p.dry_run else 'LAUF'}: Cluster {self.cluster}, Hosts in Reihenfolge: {', '.join(p.hosts)}")
            self.preflight()
            if p.dry_run:
                self.say("Ausstehende Updates je Host (Treiber/OS):")
                self.pending_report()
                self.say("Plan je Host: Drain -> Wartung -> Treiber -> OS (+Neustart, ggf. mehrere Runden) -> Pruefung -> Wartung beenden -> "
                         f"Dummy-VM zurueck -> {p.wait_min} min Ping -> naechster Host")
                self.say("Probelauf beendet: die Vorpruefung war erfolgreich.")
                return 0
            for i, h in enumerate(p.hosts, 1):
                self.update_host(h, i, len(p.hosts))
            self.say("Alle Hosts aktualisiert.")
            return 0
        except Cancelled as e:
            self.say(f"ABGEBROCHEN bei '{self.step}': {e}")
        except HostUpdateError as e:
            self.say(f"FEHLER bei '{self.step}': {e}")
        except Exception as e:  # noqa: BLE001
            self.say(f"FEHLER bei '{self.step}': {e}")
        if self.in_maint:
            self.say(f"ACHTUNG: Host {self.in_maint} bleibt im Wartungsmodus. Nach der Klaerung manuell beenden "
                     f"(Hyper-V: Resume-ClusterNode, SCVMM: Enable-SCVMHost).")
        else:
            self.say("Kein Host ist im Wartungsmodus.")
        return 1
