VCENTER TOOLBOX (WEB)
=====================
Interface web para vários admins com servidor central. Funções: capacidade/colocação de VMs, implementação de VMs, ajuste de VM (verificação), funções (vista, criar/alinhar, atribuir).
Cada admin inicia sessão com a própria conta - o servidor não usa conta de serviço; aplicam-se as suas permissões no vCenter.

Operação (resumo)
  pip install pyvmomi
  python server.py --vcenters vcenters.txt --cert server.crt --key server.key --verify-ssl
  Teste sem vCenter: python server.py --demo
Detalhes: README.md na pasta do projeto.
