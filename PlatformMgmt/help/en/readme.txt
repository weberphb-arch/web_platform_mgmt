OPERATION (short version - details in README.md)

START
  python3 server.py --demo
  python3 server.py --connections connections.txt --cert server.crt --key server.key --verify-ssl --log-file toolbox.log

CONNECTION LIST: one entry per line; vcenter:host, scvmm:host, hv:cluster-or-host (no prefix = vCenter). vCenter runs via pyvmomi, SCVMM/Hyper-V via remote PowerShell (WinRM) on the SCVMM server.

WINRM: HTTPS (5986) recommended. Second hop (SCVMM server -> Hyper-V node): Kerberos delegation/CredSSP or an explicit account (--hop-user, password in HOP_PASSWORD).
ACCOUNTS: default = the admin's own AD account on all servers. Alternatively a service account (--hv-user, password in HV_PASSWORD); users then sign in against vCenter.
LOGS: audit lines (DEPLOY, RESIZE, ROLE, ASSIGN, AFFINITY, NETBOX, NODESETUP) with user and change number.
