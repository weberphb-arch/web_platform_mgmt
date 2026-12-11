# Hyper-V direkt (Cluster oder einzelner Host). Laeuft per Remote-PowerShell auf dem Verwaltungs-Host (SCVMM-Server) und
# erreicht die Hyper-V-Knoten per Invoke-Command (zweiter Hop, siehe $Hop). $A.nodes = Knotenliste, $A.target = Cluster-/Hostname.
$nodes = @($A.nodes | ForEach-Object { [string]$_ })

function Invoke-Nodes([string[]]$To, [scriptblock]$Code, $ArgList = @()) {
    $err = @()
    $r = @(Invoke-Command -ComputerName $To @Hop -ScriptBlock $Code -ArgumentList $ArgList -ErrorAction SilentlyContinue -ErrorVariable err)
    return @{ results = $r; failed = @($err | ForEach-Object { [string]$_.TargetObject }) }
}
function Invoke-Node([string]$Node, [scriptblock]$Code, $ArgList = @()) {
    return (Invoke-Command -ComputerName $Node @Hop -ScriptBlock $Code -ArgumentList $ArgList -ErrorAction Stop)
}
function Split-VmId([string]$Id) { $p = $Id -split '\|', 2; @{ node = $p[0]; vmid = $p[1] } }

# Datensammler pro Knoten (laeuft auf dem Knoten)
$collect = {
    $cpu = @(Get-CimInstance Win32_Processor); $cs = Get-CimInstance Win32_ComputerSystem
    $vms = @(Get-VM -ErrorAction SilentlyContinue | ForEach-Object {
        @{ id = [string]$_.VMId; name = [string]$_.Name; cpu = [int]$_.ProcessorCount; ram_gb = [double]$_.MemoryStartup / 1GB
           on = ([string]$_.State -eq 'Running'); hb = [string]$_.Heartbeat }
    })
    @{ node = $env:COMPUTERNAME.ToLower(); fqdn = [string]$cs.DNSHostName
       cores = [int]((@($cpu | ForEach-Object { [int]$_.NumberOfCores }) | Measure-Object -Sum).Sum)
       threads = [int]((@($cpu | ForEach-Object { [int]$_.NumberOfLogicalProcessors }) | Measure-Object -Sum).Sum)
       ram_gb = [double]$cs.TotalPhysicalMemory / 1GB; vms = $vms }
}
function Match-Node([string]$Wanted, $results) {
    # Knotenname (evtl. FQDN) -> Ergebnis
    $short = ($Wanted -split '\.')[0].ToLower()
    return ($results | Where-Object { $_.node -eq $short } | Select-Object -First 1)
}
function Convert-Vm($v, [string]$node) {
    @{ id = "$node|$($v.id)"; name = $v.name; cpu = $v.cpu; ram_gb = $v.ram_gb; power = $(if ($v.on) { 'poweredOn' } else { 'poweredOff' })
       cluster = [string]$A.target; hotadd_cpu = $false; hotadd_ram = $false; tools = ($v.hb -match '^Ok') }
}

try {
    switch ([string]$A.op) {

        'info' {
            $r = Invoke-Command -ComputerName ([string]$A.target) @Hop -ErrorAction Stop -ScriptBlock {
                $cl = @(); try { $cl = @(Get-ClusterNode -ErrorAction Stop | ForEach-Object { [string]$_.Name }) } catch { }
                $os = Get-CimInstance Win32_OperatingSystem
                @{ nodes = $cl; os = ("{0} {1}" -f $os.Caption, $os.Version).Trim(); computer = $env:COMPUTERNAME }
            }
            $n = @($r.nodes); $isCl = ($n.Count -gt 0)
            if (-not $isCl) { $n = @([string]$r.computer) }
            Out-Result @{ nodes = $n; is_cluster = $isCl; version = [string]$r.os }
        }

        'capacity' {
            $x = Invoke-Nodes $nodes $collect
            $states = @{}
            if ($A.is_cluster) {
                try { Invoke-Node $nodes[0] { Get-ClusterNode | ForEach-Object { @{ n = ([string]$_.Name).ToLower(); s = [string]$_.State } } } | ForEach-Object { $states[$_.n] = $_.s } } catch { }
            }
            $hosts = @(); $cv = @()
            foreach ($nn in $nodes) {
                $m = Match-Node $nn $x.results
                $short = ($nn -split '\.')[0].ToLower()
                if (-not $m) { $hosts += @{ name = $nn; up = $false; cores = 0; threads = 0; ram_gb = 0 }; continue }
                $up = $true; if ($states.ContainsKey($short) -and $states[$short] -ne 'Up') { $up = $false }
                $hosts += @{ name = $nn; up = $up; cores = $m.cores; threads = $m.threads; ram_gb = $m.ram_gb }
                $cv += @($m.vms)
            }
            $on = @($cv | Where-Object { $_.on })
            Out-Result @{ clusters = @(@{
                name = [string]$A.target; hosts = $hosts; is_cluster = [bool]$A.is_cluster
                cpu_all = [int](Sum-Of ($cv | ForEach-Object { $_.cpu })); ram_all = Round1 (Sum-Of ($cv | ForEach-Object { $_.ram_gb }))
                cpu_on = [int](Sum-Of ($on | ForEach-Object { $_.cpu }));  ram_on = Round1 (Sum-Of ($on | ForEach-Object { $_.ram_gb }))
                vms_all = $cv.Count; vms_on = $on.Count }) }
        }

        'list_vms' {
            $x = Invoke-Nodes $nodes $collect
            $q = ([string]$A.q).ToLower(); $out = @()
            foreach ($m in $x.results) { foreach ($v in @($m.vms)) { if ($v.name.ToLower().Contains($q)) { $out += (Convert-Vm $v $m.node) } } }
            Out-Result @{ vms = @($out | Select-Object -First ([int]$A.limit)) }
        }
        'get_vm' {
            $p = Split-VmId ([string]$A.id)
            $m = Invoke-Node $p.node $collect
            $v = @($m.vms) | Where-Object { $_.id -eq $p.vmid } | Select-Object -First 1
            if ($v) { Out-Result @{ vm = (Convert-Vm $v $p.node) } } else { Out-Result @{ vm = $null } }
        }
        'resize' {
            $p = Split-VmId ([string]$A.id)
            Invoke-Node $p.node {
                param($id, $cpu, $ramBytes)
                $vm = Get-VM -Id $id
                Set-VMProcessor -VM $vm -Count $cpu
                if ($vm.DynamicMemoryEnabled) {
                    Set-VMMemory -VM $vm -StartupBytes $ramBytes -MinimumBytes ([math]::Min([int64]$vm.MemoryMinimum, $ramBytes)) -MaximumBytes ([math]::Max([int64]$vm.MemoryMaximum, $ramBytes))
                } else { Set-VMMemory -VM $vm -StartupBytes $ramBytes }
            } @($p.vmid, [int]$A.cpu, ([int64]$A.ram_gb * 1GB))
            Out-Result @{ ok = $true }
        }
        'shutdown' {
            $p = Split-VmId ([string]$A.id)
            Invoke-Node $p.node { param($id) Stop-VM -VM (Get-VM -Id $id) -Confirm:$false } @($p.vmid)
            Out-Result @{ ok = $true }
        }
        'power_state' {
            $p = Split-VmId ([string]$A.id)
            $s = Invoke-Node $p.node { param($id) [string](Get-VM -Id $id).State } @($p.vmid)
            Out-Result @{ power = $(if ($s -eq 'Running') { 'poweredOn' } else { 'poweredOff' }); status = [string]$s }
        }
        'power_on' {
            $p = Split-VmId ([string]$A.id)
            Invoke-Node $p.node { param($id) $v = Get-VM -Id $id; if ($v.State -ne 'Running') { Start-VM -VM $v } } @($p.vmid)
            Out-Result @{ ok = $true }
        }

        # ---- Rollen = lokale Gruppen (SIDs) auf allen Knoten
        'roles' {
            $groups = @()
            foreach ($sid in @($A.sids)) {
                $x = Invoke-Nodes $nodes { param($s)
                    $g = Get-LocalGroup -SID $s
                    $m = @(); try { $m = @(Get-LocalGroupMember -SID $s | ForEach-Object { [string]$_.Name }) } catch { }
                    @{ node = $env:COMPUTERNAME.ToLower(); group = [string]$g.Name; members = $m }
                } @([string]$sid)
                if (-not $x.results.Count) { continue }
                $nm = @{}; foreach ($r in $x.results) { $nm[[string]$r.node] = @($r.members) }
                $groups += @{ sid = [string]$sid; name = [string]@($x.results)[0].group; nodes = $nm }
            }
            Out-Result @{ groups = $groups }
        }
        'group_member' {
            $x = Invoke-Nodes $nodes { param($sid, $g, $add)
                $have = @(Get-LocalGroupMember -SID $sid -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.Name })
                if ($add -and ($have -notcontains $g)) { Add-LocalGroupMember -SID $sid -Member $g -ErrorAction Stop }
                if ((-not $add) -and ($have -contains $g)) { Remove-LocalGroupMember -SID $sid -Member $g -ErrorAction Stop }
                $true
            } @([string]$A.sid, [string]$A.principal, [bool]$A.add)
            if ($x.failed.Count) { throw ("nodes failed: " + ($x.failed -join ', ')) }
            Out-Result @{ ok = $true }
        }
        'user_groups' { Out-Result @{ groups = @(Get-UserGroups ([string]$A.user)) } }
        'ad_domains' { Out-Result @{ domains = (Get-AdDomains) } }
        'ad_groups'  { Out-Result @{ groups = (Search-AdGroups ([string]$A.dns) ([string]$A.domain) ([string]$A.q)) } }

        # ---- Deployment (VHDX-Vorlage)
        'deploy_overview' { Out-Result @{ clusters = @([string]$A.target); specs = @() } }
        'deploy_options' {
            $st = @()
            if ($A.is_cluster) {
                try {
                    $st = @(Invoke-Node $nodes[0] {
                        Get-ClusterSharedVolume | ForEach-Object { $i = @($_.SharedVolumeInfo)[0]
                            @{ name = [string]$i.FriendlyVolumeName; free_gb = [int]([double]$i.Partition.FreeSpace / 1GB); cap_gb = [int]([double]$i.Partition.Size / 1GB) } }
                    })
                } catch { }
            }
            if (-not $st.Count) {
                $st = @(Invoke-Node $nodes[0] {
                    Get-Volume | Where-Object { $_.DriveType -eq 'Fixed' -and $_.DriveLetter } | ForEach-Object {
                        @{ name = "$($_.DriveLetter):\Hyper-V"; free_gb = [int]([double]$_.SizeRemaining / 1GB); cap_gb = [int]([double]$_.Size / 1GB) } }
                })
            }
            $folder = [string]$A.tpl_folder
            if (-not $folder -and $st.Count) { $folder = (([string]$st[0].name).TrimEnd('\') + '\Templates') }
            $tpls = @()
            try {
                $tpls = @(Invoke-Node $nodes[0] { param($f) Get-ChildItem -Path $f -Include *.vhdx, *.vhd -Recurse -File -ErrorAction Stop | Sort-Object Name | ForEach-Object { @{ name = [string]$_.Name; gb = [math]::Round($_.Length / 1GB, 1) } } } @($folder))
            } catch { }
            $nets = @(Invoke-Node $nodes[0] { Get-VMSwitch | Sort-Object Name | ForEach-Object { [string]$_.Name } })
            Out-Result @{ datastores = $st; networks = $nets; templates = @($tpls | ForEach-Object { $_.name }); template_gb = $tpls
                          tpl_folder = $folder; folders = @(); hosts = $nodes; is_cluster = [bool]$A.is_cluster }
        }
        'deploy_info' {
            $names = @($A.names | ForEach-Object { [string]$_ })
            $x = Invoke-Nodes $nodes $collect
            $ex = @(); foreach ($m in $x.results) { foreach ($v in @($m.vms)) { if ($names -contains $v.name) { $ex += $v.name } } }
            $free = $null; $tg = $null
            try {
                $d = @(Invoke-Node $nodes[0] { param($f) $t = Get-Item $f -ErrorAction SilentlyContinue; if ($t) { $t.Length / 1GB } } @([string]$A.tpl_path))
                if ($d.Count) { $tg = [math]::Round([double]$d[0], 1) }
            } catch { }
            Out-Result @{ existing = $ex; ds_free_gb = $free; tpl_gb = $tg; drs = $true; host = $null; is_cluster = [bool]$A.is_cluster }
        }
        'deploy_vm' {
            # Zielknoten = Knoten mit dem meisten freien Arbeitsspeicher
            $best = $null; $bestFree = -1
            foreach ($nn in $nodes) {
                try { $f = [double](Invoke-Node $nn { (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory }) / 1MB } catch { continue }
                if ($f -gt $bestFree) { $best = $nn; $bestFree = $f }
            }
            if (-not $best) { throw 'no reachable node' }
            Invoke-Node $best {
                param($name, $folder, $tplName, $base, $gen, $cpu, $ramBytes, $sw, $ha, $power, $notes)
                $ErrorActionPreference = 'Stop'
                $src = Get-ChildItem -Path $folder -Include *.vhdx, *.vhd -Recurse -File | Where-Object { $_.Name -eq $tplName } | Select-Object -First 1
                if (-not $src) { throw "template '$tplName' not found in $folder" }
                $dir = Join-Path $base $name
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
                $vhd = Join-Path $dir ($name + $src.Extension)
                Copy-Item -Path $src.FullName -Destination $vhd -Force
                $p = @{ Name = $name; Path = $base; Generation = $gen; MemoryStartupBytes = $ramBytes; VHDPath = $vhd }
                if ($sw) { $p.SwitchName = $sw }
                $vm = New-VM @p
                Set-VMProcessor -VM $vm -Count $cpu
                if ($notes) { Set-VM -VM $vm -Notes $notes }
                if ($ha) { Add-ClusterVirtualMachineRole -VMId $vm.VMId | Out-Null }
                if ($power) { Start-VM -VM $vm }
            } @([string]$A.name, [string]$A.tpl_folder, [string]$A.template, [string]$A.datastore, [int]$A.generation, [int]$A.cpu, ([int64]$A.ram * 1GB), [string]$A.network, [bool]($A.ha -and $A.is_cluster), [bool]$A.power, [string]$A.notes)
            Out-Result @{ ok = $true; host = $best }
        }
        default { throw "unknown op $($A.op)" }
    }
}
catch { Fail $_.Exception.Message }
