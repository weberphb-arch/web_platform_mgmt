# Rolling Host-Update: KURZE Einzeloperationen; die Ablaufsteuerung (Warten, Wiederholen, Fehlerbehandlung) liegt im Server (hostupdate.py).
# $A.platform = scvmm|hv, $A.cluster = Clustername, $A.cl_nodes = Knoten des Clusters, $A.node = Zielknoten. Zweiter Hop siehe $Hop.
if ([string]$A.platform -eq 'scvmm') {
    Import-Module VirtualMachineManager -ErrorAction Stop
    $vmm = Get-SCVMMServer -ComputerName ([string]$A.vmm)
}
function Short([string]$n) { ($n -split '\.')[0].ToLower() }

# Clusterbefehle laufen auf einem erreichbaren Knoten (faellt bei Neustart eines Knotens auf den naechsten zurueck)
function Invoke-OnCluster([scriptblock]$Code, $ArgList = @()) {
    $last = $null
    foreach ($n in @($A.cl_nodes | ForEach-Object { [string]$_ })) {
        try { return (Invoke-Command -ComputerName $n @Hop -ScriptBlock $Code -ArgumentList $ArgList -ErrorAction Stop) } catch { $last = $_ }
    }
    throw $last
}
function Get-NodeInfo([string]$Node) {
    $r = Invoke-OnCluster { param($n)
        $c = Get-ClusterNode -Name $n
        $vms = @(Get-ClusterGroup | Where-Object { $_.GroupType -eq 'VirtualMachine' -and [string]$_.OwnerNode.Name -ieq $n }).Count
        @{ state = [string]$c.State; drain = [string]$c.DrainStatus; vms = $vms }
    } @((Short $Node))
    return $r
}
function Get-DummyVm([string]$Name) {
    if ([string]$A.platform -eq 'scvmm') {
        $v = Get-SCVirtualMachine -VMMServer $vmm -Name $Name -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $v) { return @{ found = $false } }
        return @{ found = $true; node = [string]$v.VMHost.Name; state = $(if ([string]$v.Status -eq 'Running') { 'Running' } else { [string]$v.Status }) }
    }
    return (Invoke-OnCluster { param($n)
        $g = Get-ClusterGroup -Name $n -ErrorAction SilentlyContinue
        if (-not $g) { return @{ found = $false } }
        @{ found = $true; node = [string]$g.OwnerNode.Name; state = $(if ([string]$g.State -eq 'Online') { 'Running' } else { [string]$g.State }) }
    } @($Name))
}
function Get-Svc([string]$Node, [string[]]$Names) {
    $r = Invoke-Command -ComputerName $Node @Hop -ErrorAction Stop -ArgumentList (, $Names) -ScriptBlock { param($names)
        $o = @{}
        foreach ($n in $names) { $s = Get-Service -Name $n -ErrorAction SilentlyContinue; $o[$n] = $(if ($s) { [string]$s.Status } else { 'Missing' }) }
        $o
    }
    $out = @{}; foreach ($k in $r.Keys) { $out[[string]$k] = [string]$r[$k] }
    return $out
}
# Windows-Update-Suche (nur zaehlen)
$pendingCode = {
    $r = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0')
    $d = 0; $o = 0
    foreach ($u in $r.Updates) { if ([int]$u.Type -eq 2) { $d++ } else { $o++ } }
    @{ driver = $d; os = $o }
}
# Installation: laeuft als geplante Aufgabe unter SYSTEM (der Windows Update Agent erlaubt Installation nicht aus einer Remote-Sitzung)
$installScript = @'
$dir = 'C:\ProgramData\ToolboxUpdate'; $res = Join-Path $dir 'result.json'
function Save($o) { $o | ConvertTo-Json -Depth 4 -Compress | Set-Content -Path $res -Encoding UTF8 }
try {
    $installed = @(); $failed = @(); $reboot = $false
    $session = New-Object -ComObject Microsoft.Update.Session
    foreach ($type in 2, 1) {                       # erst Treiber, dann Betriebssystem
        $found = $session.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0 and Type=$(if ($type -eq 2) { "'Driver'" } else { "'Software'" })")
        $coll = New-Object -ComObject Microsoft.Update.UpdateColl
        foreach ($u in $found.Updates) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; [void]$coll.Add($u) }
        if ($coll.Count -eq 0) { continue }
        $dl = $session.CreateUpdateDownloader(); $dl.Updates = $coll; [void]$dl.Download()
        $inst = $session.CreateUpdateInstaller(); $inst.Updates = $coll
        $r = $inst.Install()
        if ($r.RebootRequired) { $reboot = $true }
        for ($i = 0; $i -lt $coll.Count; $i++) {
            $rc = [int]$r.GetUpdateResult($i).ResultCode          # 2 = ok, 3 = ok mit Fehlern, 4 = fehlgeschlagen, 5 = abgebrochen
            if ($rc -eq 2) { $installed += [string]$coll.Item($i).Title } else { $failed += ("{0} (Code {1}, HRESULT {2})" -f $coll.Item($i).Title, $rc, $r.GetUpdateResult($i).HResult) }
        }
    }
    $left = $session.CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0').Updates.Count
    Save @{ done = $true; installed = $installed; failed = $failed; reboot = $reboot; pending = [int]$left }
} catch { Save @{ done = $true; installed = @(); failed = @([string]$_.Exception.Message); reboot = $false; pending = -1 } }
'@

try {
    $node = [string]$A.node
    switch ([string]$A.op) {

        'preflight' {
            $nodes = @(Invoke-OnCluster { Get-ClusterNode | ForEach-Object { @{ name = [string]$_.Name; state = [string]$_.State } } })
            $svc = @{}
            foreach ($h in @($A.hosts | ForEach-Object { [string]$_ })) { $svc[(Short $h)] = Get-Svc $h @($A.services | ForEach-Object { [string]$_ }) }
            $ping = Test-Connection -ComputerName ([string]$A.ping) -Count 2 -Quiet
            Out-Result @{ nodes = $nodes; dummy = (Get-DummyVm ([string]$A.dummy)); ping = [bool]$ping; services = $svc }
        }

        'pending' {
            $r = Invoke-Command -ComputerName $node @Hop -ScriptBlock $pendingCode -ErrorAction Stop
            Out-Result @{ driver = [int]$r.driver; os = [int]$r.os }
        }

        'drain' {
            if ([string]$A.platform -eq 'scvmm') {
                $h = Get-SCVMHost -VMMServer $vmm -ComputerName $node
                [void](Disable-SCVMHost -VMHost $h -MoveWithinCluster -RunAsynchronously)      # Live-Migration der VMs + Wartungsmodus
            } else {
                Invoke-OnCluster { param($n) Suspend-ClusterNode -Name $n -Drain | Out-Null } @((Short $node))
            }
            Out-Result @{ ok = $true }
        }
        'drain_status' { Out-Result (Get-NodeInfo $node) }

        'install_start' {
            Invoke-Command -ComputerName $node @Hop -ErrorAction Stop -ArgumentList $installScript -ScriptBlock { param($script)
                $dir = 'C:\ProgramData\ToolboxUpdate'; New-Item -ItemType Directory -Path $dir -Force | Out-Null
                Remove-Item (Join-Path $dir 'result.json') -ErrorAction SilentlyContinue
                Set-Content -Path (Join-Path $dir 'install.ps1') -Value $script -Encoding UTF8
                $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $dir 'install.ps1') + '"')
                [void](Register-ScheduledTask -TaskName 'ToolboxUpdate' -Action $act -User 'SYSTEM' -RunLevel Highest -Force)
                Start-ScheduledTask -TaskName 'ToolboxUpdate'
            }
            Out-Result @{ ok = $true }
        }
        'install_status' {
            $r = Invoke-Command -ComputerName $node @Hop -ErrorAction Stop -ScriptBlock {
                $f = 'C:\ProgramData\ToolboxUpdate\result.json'
                if (Test-Path $f) { return (Get-Content $f -Raw | ConvertFrom-Json) }
                $t = Get-ScheduledTask -TaskName 'ToolboxUpdate' -ErrorAction SilentlyContinue
                if (-not $t -or [string]$t.State -eq 'Ready') { return @{ done = $true; installed = @(); failed = @('Aufgabe beendet ohne Ergebnis'); reboot = $false; pending = -1 } }
                @{ done = $false }
            }
            Out-Result @{ done = [bool]$r.done; installed = @($r.installed | Where-Object { $_ }); failed = @($r.failed | Where-Object { $_ }); reboot = [bool]$r.reboot; pending = $(if ($null -ne $r.pending) { [int]$r.pending } else { 0 }) }
        }

        'boot_time' {
            $b = Invoke-Command -ComputerName $node @Hop -ErrorAction Stop -ScriptBlock { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o') }
            Out-Result @{ boot = [string]$b }
        }
        'reboot' {
            Invoke-Command -ComputerName $node @Hop -ErrorAction SilentlyContinue -ScriptBlock { shutdown.exe /r /t 5 /c 'Toolbox Host-Update' } | Out-Null
            Out-Result @{ ok = $true }
        }
        'node_up' {
            try {
                $b = Invoke-Command -ComputerName $node @Hop -ErrorAction Stop -ScriptBlock { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o') }
                Out-Result @{ up = $true; boot = [string]$b }
            } catch { Out-Result @{ up = $false; boot = '' } }
        }

        'check' {
            $svc = Get-Svc $node @($A.services | ForEach-Object { [string]$_ })
            $info = Get-NodeInfo $node
            $since = [string]$A.since
            $ev = Invoke-Command -ComputerName $node @Hop -ErrorAction Stop -ArgumentList $since -ScriptBlock { param($since)
                $st = if ($since) { [datetime]::Parse($since) } else { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime }
                $e = @(Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-FailoverClustering/Operational'; Level = 1, 2; StartTime = $st } -ErrorAction SilentlyContinue)
                @{ critical = @($e | Where-Object { $_.Level -eq 1 }).Count; errors = $e.Count
                   samples = @($e | Select-Object -First 3 | ForEach-Object { ('{0} #{1}: {2}' -f $_.TimeCreated.ToString('HH:mm:ss'), $_.Id, (([string]$_.Message) -replace '\s+', ' ').Substring(0, [math]::Min(160, ([string]$_.Message).Length))) }) }
            }
            $health = $true
            if ([string]$A.platform -eq 'scvmm') { $health = ([string](Get-SCVMHost -VMMServer $vmm -ComputerName $node).CommunicationState -eq 'Responding') }
            Out-Result @{ services = $svc; node_state = $info.state; critical = [int]$ev.critical; errors = [int]$ev.errors; samples = @($ev.samples); health = $health }
        }

        'resume' {
            if ([string]$A.platform -eq 'scvmm') {
                $h = Get-SCVMHost -VMMServer $vmm -ComputerName $node
                [void](Enable-SCVMHost -VMHost $h)
            } else {
                Invoke-OnCluster { param($n) Resume-ClusterNode -Name $n -Failback NoFailback | Out-Null } @((Short $node))
            }
            Out-Result @{ ok = $true }
        }

        'move_vm' {
            if ([string]$A.platform -eq 'scvmm') {
                $v = Get-SCVirtualMachine -VMMServer $vmm -Name ([string]$A.vm)
                $h = Get-SCVMHost -VMMServer $vmm -ComputerName $node
                [void](Move-SCVirtualMachine -VM $v -VMHost $h)
            } else {
                Invoke-OnCluster { param($vm, $n) Move-ClusterVirtualMachineRole -Name $vm -Node $n -MigrationType Live | Out-Null } @([string]$A.vm, (Short $node))
            }
            Out-Result @{ ok = $true }
        }
        'vm_status' { Out-Result (Get-DummyVm ([string]$A.vm)) }
        'ping' { Out-Result @{ ok = [bool](Test-Connection -ComputerName ([string]$A.target) -Count 2 -Quiet) } }

        default { throw "unknown op $($A.op)" }
    }
} catch { Fail $_.Exception.Message }
