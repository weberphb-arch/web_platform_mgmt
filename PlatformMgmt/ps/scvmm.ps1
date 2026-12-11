# SCVMM-Operationen. Laeuft per Remote-PowerShell AUF dem SCVMM-Server. $A.op = Operation, $A.vmm = SCVMM-Server.
Import-Module VirtualMachineManager -ErrorAction Stop
$vmm = Get-SCVMMServer -ComputerName ([string]$A.vmm)

function Get-VmHost($vm) { if ($vm.VMHost) { $vm.VMHost } else { $null } }
function Get-ClusterOfVm($vm) {
    $h = Get-VmHost $vm
    if (-not $h) { return $null }
    if ($h.HostCluster) { return [string]$h.HostCluster.Name }
    return [string]$h.Name
}
function Convert-Vm($v) {
    $ad = [string]$v.VMAddition
    @{
        id = [string]$v.ID; name = [string]$v.Name; cpu = [int]$v.CPUCount; ram_gb = [double]$v.Memory / 1024
        power = $(if ([string]$v.Status -eq 'Running') { 'poweredOn' } else { 'poweredOff' })
        cluster = (Get-ClusterOfVm $v); hotadd_cpu = $false; hotadd_ram = $false
        tools = [bool]($ad -match '\d')
        guest_os = $(if ($v.OperatingSystem) { [string]$v.OperatingSystem.Name } else { '' })
    }
}
function Convert-Host($h) {
    $maint = $false; try { $maint = [bool]$h.MaintenanceHost } catch { }
    if ([string]$h.OverallState -match 'Maint') { $maint = $true }
    $up = ([string]$h.CommunicationState -eq 'Responding') -and -not $maint -and ([string]$h.OverallState -notmatch 'Unresponsive')
    @{ name = [string]$h.Name; up = $up; cores = [int]$h.PhysicalCPUCount * [int]$h.CoresPerCPU; threads = [int]$h.LogicalProcessorCount; ram_gb = [double]$h.TotalMemory / 1GB }
}
function Get-Targets {
    # Cluster + einzelstehende Hosts: @{ name; nodes = Host-Objekte; is_cluster }
    $res = @(); $inCl = @{}
    foreach ($cl in @(Get-SCVMHostCluster -VMMServer $vmm | Sort-Object Name)) {
        foreach ($n in @($cl.Nodes)) { $inCl[[string]$n.Name] = $true }
        $res += @{ name = [string]$cl.Name; nodes = @($cl.Nodes); is_cluster = $true; obj = $cl }
    }
    foreach ($h in @(Get-SCVMHost -VMMServer $vmm | Where-Object { -not $inCl.ContainsKey([string]$_.Name) } | Sort-Object Name)) {
        $res += @{ name = [string]$h.Name; nodes = @($h); is_cluster = $false; obj = $null }
    }
    return $res
}
function Find-Target([string]$Name) { Get-Targets | Where-Object { $_.name -eq $Name } | Select-Object -First 1 }
function Pick-Host($t) {
    $best = $null; $bestFree = -1
    foreach ($h in $t.nodes) {
        $o = Get-SCVMHost -VMMServer $vmm -ComputerName ([string]$h.Name) | Select-Object -First 1
        if ([string]$o.CommunicationState -ne 'Responding') { continue }
        $free = [double]$o.AvailableMemory
        if ($free -gt $bestFree) { $best = $o; $bestFree = $free }
    }
    return $best
}
# Cluster-Affinitaets-Cmdlets (Windows Server 2022+): lokal, sonst auf einem Clusterknoten
function Invoke-Cl($t, [scriptblock]$Code, $Args2) {
    if (Get-Command New-ClusterAffinityRule -ErrorAction SilentlyContinue) { return (& $Code @Args2) }
    $node = [string]@($t.nodes)[0].Name
    return (Invoke-Command -ComputerName $node @Hop -ScriptBlock $Code -ArgumentList $Args2)
}
function Get-VmAs($vm) { @($vm.AvailabilitySet | Where-Object { $_ } | ForEach-Object { if ($_.PSObject.Properties['Name']) { [string]$_.Name } else { [string]$_ } }) }
function New-StrList([string[]]$x) { $l = New-Object 'System.Collections.Generic.List[string]'; foreach ($i in $x) { if ($i) { $l.Add($i) } }; , $l }
function Get-RangeOf([string]$Subnet) {
    $ip, $cidrText = $Subnet -split '/'; $cidr = [int]$cidrText
    $b = [System.Net.IPAddress]::Parse($ip).GetAddressBytes(); [Array]::Reverse($b)
    $ipInt = [uint64][BitConverter]::ToUInt32($b, 0); $max = [uint64]4294967295
    $mask = if ($cidr -eq 0) { [uint64]0 } else { ($max -shl (32 - $cidr)) -band $max }
    $net = $ipInt -band $mask; $bc = $net -bor ($max -bxor $mask)
    $first = if ($cidr -ge 31) { $net } else { $net + 1 }; $last = if ($cidr -ge 31) { $bc } else { $bc - 1 }
    $conv = { param([uint64]$n) $x = [BitConverter]::GetBytes([uint32]$n); [Array]::Reverse($x); ([System.Net.IPAddress]::new($x)).IPAddressToString }
    @{ first = (& $conv $first); last = (& $conv $last) }
}

try {
    switch ([string]$A.op) {

        'info' { Out-Result @{ version = [string]$vmm.ProductVersion } }

        'hosts' {
            $o = @()
            foreach ($t in (Get-Targets)) { foreach ($h in $t.nodes) { $o += @{ name = [string]$h.FQDN; cluster = [string]$t.name } } }
            Out-Result @{ hosts = $o }
        }

        'capacity' {
            $vms = @(Get-SCVirtualMachine -VMMServer $vmm | Where-Object { $_.VMHost })
            $by = @{}
            foreach ($v in $vms) { $k = [string]$v.VMHost.Name; if (-not $by.ContainsKey($k)) { $by[$k] = @() }; $by[$k] += $v }
            $out = @()
            foreach ($t in (Get-Targets)) {
                $hosts = @(); $cv = @()
                foreach ($h in $t.nodes) { $hosts += (Convert-Host $h); if ($by.ContainsKey([string]$h.Name)) { $cv += $by[[string]$h.Name] } }
                $on = @($cv | Where-Object { [string]$_.Status -eq 'Running' })
                $out += @{
                    name = $t.name; hosts = $hosts
                    cpu_all = [int](Sum-Of ($cv | ForEach-Object { $_.CPUCount })); ram_all = Round1 ((Sum-Of ($cv | ForEach-Object { $_.Memory })) / 1024)
                    cpu_on = [int](Sum-Of ($on | ForEach-Object { $_.CPUCount }));  ram_on = Round1 ((Sum-Of ($on | ForEach-Object { $_.Memory })) / 1024)
                    vms_all = $cv.Count; vms_on = $on.Count
                }
            }
            Out-Result @{ clusters = $out }
        }

        'list_vms' {
            $q = [string]$A.q
            $r = @(Get-SCVirtualMachine -VMMServer $vmm | Where-Object { $_.VMHost -and $_.Name -like "*$q*" } | Select-Object -First ([int]$A.limit) | ForEach-Object { Convert-Vm $_ })
            Out-Result @{ vms = $r }
        }
        'get_vm' {
            $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.id) -ErrorAction SilentlyContinue
            if (-not $v) { Out-Result @{ vm = $null } } else { Out-Result @{ vm = (Convert-Vm $v) } }
        }
        'resize' {
            $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.id)
            [void](Set-SCVirtualMachine -VM $v -CPUCount ([int]$A.cpu) -MemoryMB ([int]$A.ram_gb * 1024))
            Out-Result @{ ok = $true }
        }
        'shutdown' {
            $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.id)
            [void](Stop-SCVirtualMachine -VM $v -Shutdown)
            Out-Result @{ ok = $true }
        }
        'power_state' {
            $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.id)
            Out-Result @{ power = $(if ([string]$v.Status -eq 'Running') { 'poweredOn' } else { 'poweredOff' }); status = [string]$v.Status }
        }
        'power_on' {
            $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.id)
            if ([string]$v.Status -ne 'Running') { [void](Start-SCVirtualMachine -VM $v) }
            Out-Result @{ ok = $true }
        }

        # ---- Rollen
        'roles' {
            $r = @(Get-SCUserRole -VMMServer $vmm | ForEach-Object {
                @{ name = [string]$_.Name; profile = [string]$_.UserRoleProfile
                   members = @($_.Members | Where-Object { $_ } | ForEach-Object { if ($_.PSObject.Properties['Name']) { [string]$_.Name } else { [string]$_ } })
                   scoped = (@($_.Scope | Where-Object { $_ }).Count -gt 0) }
            })
            Out-Result @{ roles = $r }
        }
        'role_create' {
            $role = New-SCUserRole -VMMServer $vmm -Name ([string]$A.name) -UserRoleProfile ([string]$A.profile) -Description ([string]$A.description)
            if ([string]$A.profile -ne 'Administrator') {
                $hg = Get-SCVMHostGroup -VMMServer $vmm -Name 'All Hosts'
                [void](Set-SCUserRole -UserRole $role -AddScope $hg)
            }
            Out-Result @{ ok = $true }
        }
        'role_scope' {
            $role = Get-SCUserRole -VMMServer $vmm -Name ([string]$A.name)
            $hg = Get-SCVMHostGroup -VMMServer $vmm -Name 'All Hosts'
            [void](Set-SCUserRole -UserRole $role -AddScope $hg)
            Out-Result @{ ok = $true }
        }
        'role_member' {
            $role = Get-SCUserRole -VMMServer $vmm -Name ([string]$A.name)
            if ($A.add) { [void](Set-SCUserRole -UserRole $role -AddMember @([string]$A.principal)) }
            else        { [void](Set-SCUserRole -UserRole $role -RemoveMember @([string]$A.principal)) }
            Out-Result @{ ok = $true }
        }
        'user_groups' { Out-Result @{ groups = @(Get-UserGroups ([string]$A.user)) } }
        'ad_domains' { Out-Result @{ domains = (Get-AdDomains) } }
        'ad_groups'  { Out-Result @{ groups = (Search-AdGroups ([string]$A.dns) ([string]$A.domain) ([string]$A.q)) } }

        # ---- Deployment
        'deploy_overview' { Out-Result @{ clusters = @(Get-Targets | ForEach-Object { $_.name }); specs = @() } }
        'deploy_options' {
            $t = Find-Target ([string]$A.cluster)
            if (-not $t) { throw "Cluster/Host '$($A.cluster)' not found" }
            $st = @()
            if ($t.is_cluster) {
                foreach ($v in @($t.obj.SharedVolumes)) { $st += @{ name = [string]$v.Name; free_gb = [int]([double]$v.FreeSpace / 1GB); cap_gb = [int]([double]$v.Capacity / 1GB) } }
            }
            if (-not $st.Count) { foreach ($p in @(@($t.nodes)[0].VMPaths)) { $st += @{ name = [string]$p; free_gb = $null; cap_gb = $null } } }
            Out-Result @{
                datastores = $st
                networks = @(Get-SCVMNetwork -VMMServer $vmm | Sort-Object Name | ForEach-Object { [string]$_.Name })
                templates = @(Get-SCVMTemplate -VMMServer $vmm | Sort-Object Name | ForEach-Object { [string]$_.Name })
                folders = @(); hosts = @($t.nodes | ForEach-Object { [string]$_.Name }); is_cluster = $t.is_cluster
            }
        }
        'deploy_info' {
            $t = Find-Target ([string]$A.cluster)
            $names = @($A.names | ForEach-Object { [string]$_ })
            $ex = @(Get-SCVirtualMachine -VMMServer $vmm | Where-Object { $names -contains $_.Name } | ForEach-Object { [string]$_.Name })
            $free = $null
            if ($t -and $t.is_cluster) { $vol = @($t.obj.SharedVolumes) | Where-Object { [string]$_.Name -eq [string]$A.datastore } | Select-Object -First 1; if ($vol) { $free = [double][int]([double]$vol.FreeSpace / 1GB) } }
            Out-Result @{ existing = $ex; ds_free_gb = $free; tpl_gb = $null; drs = $true; host = $null; is_cluster = [bool]($t -and $t.is_cluster) }
        }
        'deploy_vm' {
            $t = Find-Target ([string]$A.cluster)
            if (-not $t) { throw "Cluster/Host '$($A.cluster)' not found" }
            $target = Pick-Host $t
            if (-not $target) { throw 'no responding host' }
            $n = [string]$A.name
            $tpl = Get-SCVMTemplate -VMMServer $vmm -Name ([string]$A.template) | Select-Object -First 1
            $cfg = New-SCVMConfiguration -VMTemplate $tpl -Name $n
            try { [void](Set-SCVMConfiguration -VMConfiguration $cfg -ComputerName $n) } catch { }
            [void](Set-SCVMConfiguration -VMConfiguration $cfg -VMHost $target -VMLocation ([string]$A.datastore))
            [void](Update-SCVMConfiguration -VMConfiguration $cfg)
            $newVm = New-SCVirtualMachine -Name $n -VMConfiguration $cfg
            $sp = @{ VM = $newVm; CPUCount = [int]$A.cpu; MemoryMB = ([int]$A.ram * 1024) }
            if ($A.notes) { $sp.Description = [string]$A.notes }
            [void](Set-SCVirtualMachine @sp)
            if ($A.network) {
                $vn = Get-SCVMNetwork -VMMServer $vmm -Name ([string]$A.network) | Select-Object -First 1
                $na = Get-SCVirtualNetworkAdapter -VM $newVm | Select-Object -First 1
                if ($na) { [void](Set-SCVirtualNetworkAdapter -VirtualNetworkAdapter $na -VMNetwork $vn) }
            }
            if ($A.power) { [void](Start-SCVirtualMachine -VM $newVm) }
            Out-Result @{ ok = $true; host = [string]$target.Name }
        }

        # ---- Affinitaet
        'aff_clusters' { Out-Result @{ clusters = @(Get-SCVMHostCluster -VMMServer $vmm | Sort-Object Name | ForEach-Object { [string]$_.Name }) } }
        'aff_vms' {
            $t = Find-Target ([string]$A.cluster)
            $seen = @{}; $out = @()
            foreach ($h in $t.nodes) {
                foreach ($v in @(Get-SCVirtualMachine -VMHost $h -ErrorAction SilentlyContinue)) {
                    if ($seen.ContainsKey([string]$v.ID)) { continue }
                    $seen[[string]$v.ID] = $true
                    $out += @{ id = [string]$v.ID; name = [string]$v.Name; host = ([string]$v.VMHost.Name -split '\.')[0]; availability_sets = @(Get-VmAs $v) }
                }
            }
            $mode = 'None'
            if (Get-Command New-ClusterAffinityRule -ErrorAction SilentlyContinue) { $mode = 'Local' }
            else {
                try { if (Invoke-Command -ComputerName ([string]@($t.nodes)[0].Name) @Hop -ScriptBlock { [bool](Get-Command New-ClusterAffinityRule -ErrorAction SilentlyContinue) }) { $mode = 'Remote' } } catch { }
            }
            $rules = @()
            if ($mode -ne 'None') {
                try {
                    $rules = @(Invoke-Cl $t {
                        param($cl)
                        Get-ClusterAffinityRule -Cluster $cl | ForEach-Object {
                            @{ name = [string]$_.Name; rule_type = [string]$_.RuleType
                               groups = @($_.Groups | Where-Object { $_ } | ForEach-Object { if ($_.PSObject.Properties['Name']) { [string]$_.Name } else { [string]$_ } }) }
                        }
                    } @([string]$t.name))
                } catch { }
            }
            $as = @()
            try { $as = @(Get-SCAvailabilitySetName -VMMServer $vmm | ForEach-Object { if ($_.PSObject.Properties['Name']) { [string]$_.Name } else { [string]$_ } } | Sort-Object -Unique) } catch { }
            Out-Result @{ vms = $out; cluster_rules = $rules; cluster_mode = $mode; availability_set_names = $as }
        }
        'aff_apply' {
            $t = Find-Target ([string]$A.cluster)
            $ids = @($A.vm_ids | ForEach-Object { [string]$_ }); $name = [string]$A.name
            $log = @()
            $vmsel = @($ids | ForEach-Object { Get-SCVirtualMachine -VMMServer $vmm -ID $_ })
            if ([string]$A.mode -eq 'separate') {
                foreach ($v in $vmsel) {
                    $ex = @(Get-VmAs $v)
                    if ($ex -contains $name) { $log += @{ k = 'VmAlready'; a = [string]$v.Name }; continue }
                    [void](Set-SCVirtualMachine -VM $v -AvailabilitySetNames (New-StrList ($ex + $name)))
                    $log += @{ k = 'VmAdded'; a = [string]$v.Name }
                }
            } else {
                $names = @($vmsel | ForEach-Object { [string]$_.Name })
                $res = @(Invoke-Cl $t {
                    param($cl, $ruleName, $vmNames)
                    $o = @()
                    if (Get-ClusterAffinityRule -Cluster $cl -Name $ruleName -ErrorAction SilentlyContinue) { $o += @{ k = 'RuleExists'; a = $ruleName } }
                    else { New-ClusterAffinityRule -Cluster $cl -Name $ruleName -RuleType SameNode | Out-Null; $o += @{ k = 'RuleCreated'; a = $ruleName } }
                    $groups = @(Get-ClusterGroup -Cluster $cl)
                    foreach ($n in $vmNames) {
                        $g = $groups | Where-Object { $_.Name -eq $n } | Select-Object -First 1
                        if (-not $g) { $o += @{ k = 'GroupMissing'; a = $n }; continue }
                        try { Add-ClusterGroupToAffinityRule -Cluster $cl -Name $ruleName -Groups $g.Name; $o += @{ k = 'GroupAdded'; a = [string]$g.Name } }
                        catch { $o += @{ k = 'Error'; a = $n; b = $_.Exception.Message } }
                    }
                    foreach ($g in ($groups | Where-Object { $vmNames -contains $_.Name })) { $o += @{ k = 'Owner'; a = [string]$g.Name; b = [string]$g.OwnerNode } }
                    $o
                } @([string]$t.name, $name, $names))
                foreach ($r in $res) { $log += @{ k = [string]$r.k; a = [string]$r.a; b = [string]$r.b } }
            }
            Out-Result @{ log = $log }
        }
        'aff_remove' {
            $t = Find-Target ([string]$A.cluster)
            $vmn = [string]$A.vm; $rule = [string]$A.name
            if ([string]$A.kind -eq 'AS') {
                $v = Get-SCVirtualMachine -VMMServer $vmm -ID ([string]$A.vm_id)
                [void](Set-SCVirtualMachine -VM $v -AvailabilitySetNames (New-StrList (@(Get-VmAs $v) | Where-Object { $_ -ne $rule })))
            } else {
                [void](Invoke-Cl $t { param($cl, $n, $g) Remove-ClusterGroupFromAffinityRule -Cluster $cl -Name $n -Groups $g } @([string]$t.name, $rule, $vmn))
            }
            Out-Result @{ ok = $true }
        }
        'aff_delete_rule' {
            $t = Find-Target ([string]$A.cluster)
            [void](Invoke-Cl $t { param($cl, $n) Remove-ClusterAffinityRule -Cluster $cl -Name $n -Confirm:$false } @([string]$t.name, [string]$A.name))
            Out-Result @{ ok = $true }
        }

        # ---- NetBox -> Netzwerke
        'net_create' {
            $log = @()
            foreach ($n in @($A.networks)) {
                $ln = [string]$n.ln; $lnd = [string]$n.site; $vmn = [string]$n.vmnet; $pool = [string]$n.pool
                if (Get-SCLogicalNetwork -VMMServer $vmm -Name $ln -ErrorAction SilentlyContinue) { $log += @{ k = 'exists'; a = $ln }; continue }
                $range = Get-RangeOf ([string]$n.prefix)
                $lnObj = New-SCLogicalNetwork -VMMServer $vmm -Name $ln -LogicalNetworkDefinitionIsolation $true -EnableNetworkVirtualization $false -UseGRE $false -IsPVLAN $false
                $hostGroups = @(Get-SCVMHostGroup -VMMServer $vmm -Name 'All Hosts')
                $subnetVlan = New-SCSubnetVLan -Subnet ([string]$n.prefix) -VLanID ([int]$n.vid)
                $lndObj = New-SCLogicalNetworkDefinition -Name $lnd -LogicalNetwork $lnObj -VMHostGroup $hostGroups -SubnetVLan @($subnetVlan)
                $vmNet = New-SCVMNetwork -VMMServer $vmm -Name $vmn -LogicalNetwork $lnObj -IsolationType 'VLANNetwork'
                $null = New-SCVMSubnet -Name $vmn -LogicalNetworkDefinition $lndObj -SubnetVLan @($subnetVlan) -VMNetwork $vmNet
                $null = New-SCStaticIPAddressPool -Name $pool -LogicalNetworkDefinition $lndObj -Subnet ([string]$n.prefix) -IPAddressRangeStart $range.first -IPAddressRangeEnd $range.last `
                            -DefaultGateway @() -DNSServer @() -DNSSuffix '' -DNSSearchSuffix @() -NetworkRoute @()
                $log += @{ k = 'created'; a = [string]$n.suffix }
                foreach ($pp in @($A.uplinks)) {
                    $prof = Get-SCNativeUplinkPortProfile -VMMServer $vmm -Name ([string]$pp) -ErrorAction SilentlyContinue
                    if (-not $prof) { $log += @{ k = 'uplinkmissing'; a = [string]$pp }; continue }
                    $null = Set-SCNativeUplinkPortProfile -NativeUplinkPortProfile $prof -Name ([string]$pp) -Description '' -EnableNetworkVirtualization $false `
                                -LBFOLoadBalancingAlgorithm 'HostDefault' -LBFOTeamMode 'SwitchIndependent' -AddLogicalNetworkDefinition @($lndObj)
                    $log += @{ k = 'uplinkbound'; a = [string]$pp }
                }
            }
            Out-Result @{ log = $log }
        }
        'net_check' {
            $ex = @(); foreach ($n in @($A.networks)) { if (Get-SCLogicalNetwork -VMMServer $vmm -Name ([string]$n.ln) -ErrorAction SilentlyContinue) { $ex += [string]$n.ln } }
            Out-Result @{ existing = $ex }
        }
        default { throw "unknown op $($A.op)" }
    }
}
catch { Fail $_.Exception.Message }
