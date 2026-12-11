BETRIEB (Kurzfassung - Details in der README.md)

START
  python3 server.py --demo
  python3 server.py --connections connections.txt --cert server.crt --key server.key --verify-ssl --log-file toolbox.log

VERBINDUNGSLISTE: eine Zeile pro Eintrag; vcenter:host, scvmm:host, hv:cluster-oder-host (ohne Präfix = vCenter). vCenter laufen über pyvmomi, SCVMM/Hyper-V über Remote-PowerShell (WinRM) auf dem SCVMM-Server.

WINRM: HTTPS (5986) empfohlen. Zweiter Hop (SCVMM-Server -> Hyper-V-Knoten): Kerberos-Delegierung/CredSSP oder explizites Konto (--hop-user, Kennwort in HOP_PASSWORD).
KONTEN: Standard = eigenes AD-Konto des Admins an allen Servern. Alternativ ein Dienstkonto (--hv-user, Kennwort in HV_PASSWORD); die Benutzer melden sich dann am vCenter an.
LOGS: Audit-Zeilen (DEPLOY, RESIZE, ROLE, ASSIGN, AFFINITY, NETBOX, NODESETUP) mit Benutzer und Change-Nummer.
