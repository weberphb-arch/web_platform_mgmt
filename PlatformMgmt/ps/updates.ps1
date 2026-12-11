# Update-Suche (nur lesend): fehlende Windows-Updates und -Treiber per Windows Update Agent (COM) auf Hosts und VMs.
# $A.hosts / $A.vms = Computernamen. Die Suche laeuft per Invoke-Command auf dem jeweiligen System (zweiter Hop siehe $Hop).
# Quelle ist, was das System selbst konfiguriert hat (WSUS-Richtlinie oder Microsoft Update). Nichts wird heruntergeladen oder installiert.
$scan = {
    $os = Get-CimInstance Win32_OperatingSystem
    $ubr = ''
    try { $ubr = [string](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop).UBR } catch { }
    $build = ("{0}{1}" -f $os.Version, $(if ($ubr) { ".$ubr" } else { '' }))
    $s = New-Object -ComObject Microsoft.Update.Session
    $r = $s.CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0')
    $list = @()
    foreach ($u in $r.Updates) {
        $d = @{
            id = [string]$u.Identity.UpdateID; title = [string]$u.Title; type = [int]$u.Type
            kb = @($u.KBArticleIDs | ForEach-Object { [string]$_ }); cves = @($u.CveIDs | ForEach-Object { [string]$_ })
            msrc = [string]$u.MsrcSeverity; reboot = ([int]$u.InstallationBehavior.RebootBehavior -ne 0)
        }
        if ([int]$u.Type -eq 2) {
            try { $d.driver_ver = [string]$u.DriverVerDate; $d.driver_date = ([datetime]$u.DriverVerDate).ToString('yyyy-MM-dd') } catch { }
            try { $d.title = ("{0} ({1} {2})" -f $u.Title, $u.DriverManufacturer, $u.DriverModel).Trim() } catch { }
        }
        $list += $d
    }
    @{ node = $env:COMPUTERNAME.ToLower(); build = $build; updates = $list }
}
function Scan-Systems([string[]]$Names) {
    if (-not $Names -or $Names.Count -eq 0) { return @{ results = @(); failed = @() } }
    $err = @()
    $r = @(Invoke-Command -ComputerName $Names @Hop -ScriptBlock $scan -ThrottleLimit 16 -ErrorAction SilentlyContinue -ErrorVariable err)
    return @{ results = $r; failed = @($err | ForEach-Object { [string]$_.TargetObject } | Where-Object { $_ } | Sort-Object -Unique) }
}

try {
    switch ([string]$A.op) {
        'scan' {
            $h = Scan-Systems @($A.hosts | ForEach-Object { [string]$_ })
            $v = Scan-Systems @($A.vms | ForEach-Object { [string]$_ })
            Out-Result @{ hosts = $h; vms = $v }
        }
        default { throw "unknown op $($A.op)" }
    }
} catch { Fail $_.Exception.Message }
