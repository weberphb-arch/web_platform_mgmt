VCENTER TOOLBOX (WEB)
=====================
Interface web pour plusieurs admins avec un serveur central. Fonctions : capacité/placement de VM, déploiement de VM, ajustement de VM (contrôle), rôles (vue, création/alignement, attribution).
Chaque admin se connecte avec son propre compte - le serveur n'utilise aucun compte de service ; vos droits vCenter s'appliquent.

Exploitation (résumé)
  pip install pyvmomi
  python server.py --vcenters vcenters.txt --cert server.crt --key server.key --verify-ssl
  Test sans vCenter : python server.py --demo
Détails : README.md dans le dossier du projet.
