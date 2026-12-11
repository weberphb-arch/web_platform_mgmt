# Gemeinsamer Vorspann (wird vom Server vor jedes Skript gestellt). $JsonText wird vom Server als Literal gesetzt.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$A = $JsonText | ConvertFrom-Json

function Out-Result($o) { ConvertTo-Json -InputObject $o -Depth 8 -Compress }
function Fail($msg) { Out-Result @{ __error = [string]$msg } }

# Zugangsdaten fuer den zweiten Hop (SCVMM-Server -> Hyper-V-Hosts / Cluster). Leer = Identitaet der Sitzung (CredSSP/Delegierung).
function Get-Hop {
    if ($A.hop_user) {
        $sec = ConvertTo-SecureString ([string]$A.hop_pwd) -AsPlainText -Force
        return @{ Credential = (New-Object System.Management.Automation.PSCredential([string]$A.hop_user, $sec)) }
    }
    return @{}
}
$Hop = Get-Hop

function Sum-Of($x) { $m = @($x) | Measure-Object -Sum; if ($m.Sum) { [double]$m.Sum } else { 0.0 } }
function Round1($x) { [math]::Round([double]$x, 2) }

# ---- AD-Gruppensuche (LDAP, mit den Zugangsdaten des zweiten Hops bzw. der Sitzung)
function Get-LdapEntry([string]$Path) {
    if ($A.hop_user) { return New-Object System.DirectoryServices.DirectoryEntry($Path, [string]$A.hop_user, [string]$A.hop_pwd) }
    return New-Object System.DirectoryServices.DirectoryEntry($Path)
}
function Get-AdDomains {
    $res = @()
    try {
        $forest = [System.DirectoryServices.ActiveDirectory.Forest]::GetCurrentForest()
        foreach ($d in $forest.Domains) {
            $nb = ($d.Name -split '\.')[0].ToUpper()
            try {
                $root = Get-LdapEntry "LDAP://$($d.Name)/RootDSE"
                $cfg = [string]$root.Properties['configurationNamingContext'][0]
                $dn  = [string]$root.Properties['defaultNamingContext'][0]
                $s = New-Object System.DirectoryServices.DirectorySearcher((Get-LdapEntry "LDAP://CN=Partitions,$cfg"), "(&(objectClass=crossRef)(nCName=$dn))", @('nETBIOSName'))
                $r = $s.FindOne(); if ($r) { $nb = [string]$r.Properties['netbiosname'][0] }
            } catch { }
            $res += @{ name = $nb; dns = [string]$d.Name }
        }
    } catch { $res += @{ name = $env:USERDOMAIN; dns = $env:USERDNSDOMAIN } }
    return , $res
}
function Search-AdGroups([string]$DnsDomain, [string]$Netbios, [string]$Query) {
    $q = $Query -replace '[\\*()\x00/]', ''
    $s = New-Object System.DirectoryServices.DirectorySearcher((Get-LdapEntry "LDAP://$DnsDomain"), "(&(objectCategory=group)(|(sAMAccountName=*$q*)(cn=*$q*)))", @('sAMAccountName', 'displayName', 'cn'))
    $s.PageSize = 200; $s.SizeLimit = 200
    $out = @()
    foreach ($r in $s.FindAll()) {
        $sam = [string]$r.Properties['samaccountname'][0]
        $full = ''; if ($r.Properties['displayname'].Count) { $full = [string]$r.Properties['displayname'][0] }
        $out += @{ principal = "$Netbios\$sam"; full_name = $full }
    }
    return , @($out | Sort-Object { $_.principal } | Select-Object -First 200)
}

# Gruppen eines Benutzers (inkl. verschachtelter, wie im Token): Eingabe DOMAIN\name oder name@domain
function Get-UserGroups([string]$User) {
    Add-Type -AssemblyName System.DirectoryServices.AccountManagement
    $dom = $null; $sam = $User
    if ($User -match '^(.+)\\(.+)$') { $dom = $Matches[1]; $sam = $Matches[2] }
    elseif ($User -match '^(.+)@(.+)$') { $dom = $Matches[2]; $sam = $Matches[1] }
    $ctx = if ($dom) { New-Object System.DirectoryServices.AccountManagement.PrincipalContext('Domain', $dom) } else { New-Object System.DirectoryServices.AccountManagement.PrincipalContext('Domain') }
    $u = [System.DirectoryServices.AccountManagement.UserPrincipal]::FindByIdentity($ctx, [System.DirectoryServices.AccountManagement.IdentityType]::SamAccountName, $sam)
    if (-not $u) { return @() }
    return @($u.GetAuthorizationGroups() | ForEach-Object { [string]$_.SamAccountName } | Where-Object { $_ } | Sort-Object -Unique)
}
