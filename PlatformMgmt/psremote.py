"""Remote-PowerShell (PSRP ueber WinRM, pypsrp). Fuehrt die Skripte aus ps/ auf dem Verwaltungs-Host aus (SCVMM-Server).

Der Server baut je Aufruf: $JsonText (Argumente als Literal) + common.ps1 + <skript>.ps1. Die Skripte geben genau eine JSON-Zeile aus
(oder bei Fehlern {"__error": "..."}). Es werden keine Dateien auf dem Ziel angelegt; Kennwoerter stehen nicht im Skripttext des Servers,
sondern nur im verschluesselten PSRP-Kanal (Hinweis zu ScriptBlock-Logging im README)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Callable

PS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ps")


class PsError(Exception):
    """Fehler aus dem PowerShell-Skript oder der Verbindung."""


class PsAuthError(PsError):
    """Anmeldung am WinRM-Endpunkt abgelehnt."""


@dataclass
class PsSettings:
    auth: str = "negotiate"        # negotiate | kerberos | ntlm | credssp | basic
    ssl: bool = True
    port: int | None = None        # Standard 5986 (ssl) bzw. 5985
    verify: bool | str = True      # True | False | Pfad zum CA-Bundle
    timeout: int = 120             # Sekunden je Operation
    gateway: str = ""              # Verwaltungs-Host fuer hv:-Verbindungen (Standard: erster scvmm:-Eintrag)
    user: str = ""                 # Dienstkonto fuer SCVMM/Hyper-V (leer = Konto des angemeldeten Admins)
    password: str = ""
    hop_user: str = ""             # explizite Zugangsdaten fuer den zweiten Hop (leer = Delegierung/CredSSP)
    hop_password: str = ""
    tpl_folder: str = ""           # Standard-Vorlagenordner fuer Hyper-V (VHDX)


def read_script(name: str) -> str:
    with open(os.path.join(PS_DIR, name + ".ps1"), encoding="utf-8-sig") as f:
        return f.read()


def build_script(script: str, args: dict) -> str:
    """Literal ist ASCII-only JSON ('' verdoppelt) - dadurch keine Kodierungs- oder Quoting-Probleme."""
    lit = json.dumps(args, ensure_ascii=True).replace("'", "''")
    return f"$JsonText = '{lit}'\n" + read_script("common") + "\n" + read_script(script)


def parse_output(out: Any) -> Any:
    lines = [str(x).strip() for x in (out or []) if str(x).strip()]
    if not lines:
        raise PsError("empty result from remote PowerShell")
    try:
        data = json.loads(lines[-1])
    except ValueError as e:
        raise PsError(f"unexpected output: {lines[-1][:300]}") from e
    if isinstance(data, dict) and "__error" in data:
        raise PsError(str(data["__error"]))
    return data


class PsRemote:
    """Duenne Huelle um pypsrp; austauschbar (Tests: FakeRemote)."""

    def __init__(self, settings: PsSettings):
        self.s = settings

    def _wsman(self, host: str, user: str, pwd: str):
        try:
            from pypsrp.wsman import WSMan
        except ImportError as e:  # pragma: no cover
            raise PsError("pypsrp fehlt - bitte 'pip install pypsrp' ausfuehren (oder --demo verwenden).") from e
        kw: dict[str, Any] = dict(username=user, password=pwd, ssl=self.s.ssl, auth=self.s.auth,
                                  cert_validation=self.s.verify, operation_timeout=self.s.timeout,
                                  connection_timeout=min(30, self.s.timeout))
        if self.s.port:
            kw["port"] = self.s.port
        return WSMan(host, **kw)

    @staticmethod
    def _wrap(e: Exception) -> PsError:
        msg = str(e)
        low = msg.lower()
        if "authentication" in low or "401" in low or "credentials were rejected" in low or "logon failure" in low:
            return PsAuthError(msg)
        return PsError(msg)

    def run(self, host: str, user: str, pwd: str, script: str, args: dict) -> Any:
        from_ps = build_script(script, args)
        try:
            from pypsrp.powershell import PowerShell, RunspacePool
            with self._wsman(host, user, pwd) as ws, RunspacePool(ws) as pool:
                ps = PowerShell(pool)
                ps.add_script(from_ps)
                out = ps.invoke()
                if ps.had_errors and not out:
                    errs = "; ".join(str(e) for e in ps.streams.error)
                    raise PsError(errs or "remote PowerShell reported errors")
        except PsError:
            raise
        except Exception as e:  # noqa: BLE001
            raise self._wrap(e) from e
        return parse_output(out)

    def stream(self, host: str, user: str, pwd: str, script: str, args: dict, on_line: Callable[[str], None]) -> None:
        """Wie run(), liefert aber jede Ausgabezeile sofort (Node Setup). Faellt auf invoke() zurueck, wenn die Streaming-API fehlt."""
        from_ps = build_script(script, args)
        try:
            from pypsrp.powershell import PowerShell, RunspacePool
            with self._wsman(host, user, pwd) as ws, RunspacePool(ws) as pool:
                ps = PowerShell(pool)
                ps.add_script(from_ps)
                try:
                    import time
                    ps.begin_invoke()
                    seen = 0
                    while True:
                        ps.poll_invoke(timeout=2)
                        for line in list(ps.output)[seen:]:
                            on_line(str(line))
                        seen = len(ps.output)
                        if str(getattr(ps.state, "name", ps.state)).upper() not in ("RUNNING", "1"):
                            break
                        time.sleep(0.2)
                    ps.end_invoke()
                    for line in list(ps.output)[seen:]:
                        on_line(str(line))
                except (AttributeError, TypeError):
                    for line in ps.invoke() or []:
                        on_line(str(line))
                if ps.had_errors:
                    for e in ps.streams.error:
                        on_line(f"ERROR: {e}")
        except Exception as e:  # noqa: BLE001
            raise self._wrap(e) from e
