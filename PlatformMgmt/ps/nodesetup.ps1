# Node Setup (Hyper-V-Rolle, Firewall, Agenten, Hosts-Datei) - laeuft auf dem Verwaltungs-Host und verbindet per PSSession zum neuen Host.
# Ausgabe: eine Textzeile pro Write-Output (der Server liest sie fortlaufend in das Job-Protokoll).
$o = $A.options
$HostName = [string]$A.host; $Scvmm = [string]$A.scvmm; $Src = [string]$A.source
$failed = 0
function Log([string]$m) { Write-Output ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $m) }
function Step([string]$Name, [scriptblock]$Code) {
    Log ">>> $Name"
    try { & $Code; Log "    OK: $Name" } catch { $script:failed++; Log "    ERROR in '$Name': $($_.Exception.Message)" }
}
$sp = @{ ComputerName = $HostName }; foreach ($k in $Hop.Keys) { $sp[$k] = $Hop[$k] }
try { Log "Connecting to $HostName (WinRM) ..."; $s = New-PSSession @sp; Log 'Connected.' }
catch { Log "ERROR: cannot connect to ${HostName}: $($_.Exception.Message)"; Write-Output '::DONE::1'; return }
try {
    if ($o.hv_install) {
        Step 'Install Hyper-V role and features' {
            $out = Invoke-Command -Session $s -ArgumentList (, [string[]]@($o.features)) -ScriptBlock {
                param($Features)
                $res = @()
                $os = Get-CimInstance Win32_OperatingSystem; $cpu = @(Get-CimInstance Win32_Processor)
                $res += "Virtualization enabled in firmware: " + (@($cpu | Where-Object { $_.VirtualizationFirmwareEnabled }).Count -eq $cpu.Count)
                if ($os.ProductType -eq 1) {
                    $r = Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -NoRestart
                    $res += 'Installed: Microsoft-Hyper-V-All'; $res += "Restart required: $($r.RestartNeeded)"
                } else {
                    $todo = @()
                    foreach ($f in $Features) { $w = Get-WindowsFeature -Name $f -ErrorAction Stop; if ($w.Installed) { $res += "Already installed: $f" } else { $todo += $f } }
                    if ($todo.Count) {
                        $r = Install-WindowsFeature -Name $todo -IncludeManagementTools -ErrorAction Stop
                        if (-not $r.Success) { throw "Install-WindowsFeature: ExitCode $($r.ExitCode)" }
                        foreach ($f in $todo) { $res += "Installed: $f" }
                        $res += "Restart required: $($r.RestartNeeded)"
                    }
                }
                $res
            }
            $out | ForEach-Object { Log "    $_" }
        }
    }
    if ($o.fw_logging) {
        Step 'Enable firewall logging' {
            Invoke-Command -Session $s -ScriptBlock {
                $p = Join-Path $env:windir 'System32\LogFiles\Firewall'
                if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
                $acl = Get-Acl $p
                $acl.SetAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule('NT SERVICE\mpssvc', 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
                Set-Acl -Path $p -AclObject $acl
                Set-NetFirewallProfile -Profile Domain -LogBlocked True -LogMaxSize 20000 -LogFileName '%systemroot%\system32\LogFiles\Firewall\pfirewall.log'
            }
        }
    }
    if ($o.fw_scvmm) {
        Step "Create SCVMM firewall rules ($Scvmm)" {
            $ip = [System.Net.Dns]::GetHostAddresses($Scvmm) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1
            if (-not $ip) { throw "cannot resolve $Scvmm" }
            Log "    SCVMM IP: $($ip.IPAddressToString)"
            $rules = @(
                @{ Name = 'IN_VMM-Server-2-VMM-Agent';            Ports = @('80', '135', '139', '445') },
                @{ Name = 'IN_VMM-Server-2-VMM-Agent_BITS';       Ports = @('443') },
                @{ Name = 'IN_VMM-Server-2-VMM-Agent_WinRM';      Ports = @('5985') },
                @{ Name = 'IN_VMM-Server-2-VMM-Agent_WinRM(SSL)'; Ports = @('5986') },
                @{ Name = 'IN_VMM-Server-2-VMM-Agent_DynRPC';     Ports = @('49152-65535') })
            $res = Invoke-Command -Session $s -ArgumentList $ip.IPAddressToString, $rules -ScriptBlock {
                param($RemoteIp, $Rules)
                foreach ($r in $Rules) {
                    if (Get-NetFirewallRule -Name $r.Name -ErrorAction SilentlyContinue) { "Already exists: $($r.Name)"; continue }
                    New-NetFirewallRule -Name $r.Name -DisplayName $r.Name -Description 'Used by the VMM agent' -Direction Inbound -Enabled True -Action Allow -Profile Domain `
                        -RemoteAddress $RemoteIp -LocalPort ([string[]]$r.Ports) -Protocol TCP | Out-Null
                    "Created: $($r.Name)"
                }
            }
            $res | ForEach-Object { Log "    $_" }
        }
    }
    if ($o.copy) {
        Step 'Copy install files' {
            Invoke-Command -Session $s -ScriptBlock { New-Item -ItemType Directory -Force -Path 'C:\Install\CWA', 'C:\Install\Networker' | Out-Null }
            Copy-Item -Path "$Src\CWA\*" -Destination 'C:\Install\CWA' -ToSession $s -Recurse -Force
            Copy-Item -Path "$Src\networker\*" -Destination 'C:\Install\Networker' -ToSession $s -Recurse -Force
            Copy-Item -Path "$Src\FlexeraAgent\*.*" -Destination 'C:\ProgramData' -ToSession $s -Recurse -Force
        }
    }
    if ($o.cwa) {
        Step 'Install CWA' {
            $out = Invoke-Command -Session $s -ScriptBlock {
                Set-Location 'C:\Install\CWA\CWA_Certificat'; & .\Install_Cer.ps1
                Set-Location 'C:\Install\CWA'; cmd.exe /c 'HECHMD.DE_Domain_install.cmd'
                "HECHMD.DE_Domain_install.cmd: $LASTEXITCODE"
            }
            $out | Select-Object -Last 1 | ForEach-Object { Log "    $_" }
        }
    }
    if ($o.networker) {
        Step 'Install Dell Networker' {
            $out = Invoke-Command -Session $s -ScriptBlock {
                $dir = 'C:\Install\Networker'
                foreach ($j in @(@('lgtoclnt-19.12.0.1.exe', '/s /q'), @('lgtoxtdclnt-19.12.0.1.exe', '/v /s /q ConfigureFirewall=1 StartServices=1 /norestart'), @('NWVSS.exe', '/s /q'))) {
                    $p = Start-Process -FilePath (Join-Path $dir $j[0]) -ArgumentList $j[1] -Wait -PassThru
                    "{0}: {1}" -f $j[0], $p.ExitCode
                }
            }
            $out | ForEach-Object { Log "    $_" }
        }
    }
    if ($o.hosts) {
        Step 'Extend hosts file' {
            $out = Invoke-Command -Session $s -ScriptBlock {
                $file = 'C:\Windows\System32\drivers\etc\hosts'; $current = Get-Content $file
                foreach ($e in @(
                    @{ Key = 'hdsnwsrv01.hmd.de';                   Line = "10.254.16.119`thdsnwsrv01.hmd.de`thdsnwsrv01" },
                    @{ Key = 'DE-RES-NWDD01.backup.cdn-support.eu'; Line = "10.254.16.101`tDE-RES-NWDD01.backup.cdn-support.eu`tDE-RES-NWDD01" },
                    @{ Key = 'DE-RES-NWDD02.backup.cdn-support.eu'; Line = "10.254.16.105`tDE-RES-NWDD02.backup.cdn-support.eu`tDE-RES-NWDD02" })) {
                    if ($current -match [regex]::Escape($e.Key)) { "Already exists: $($e.Key)" } else { Add-Content -Path $file -Value $e.Line; "Added: $($e.Key)" }
                }
            }
            $out | ForEach-Object { Log "    $_" }
        }
    }
    if ($o.restart) {
        Step 'Restart server' {
            Invoke-Command -Session $s -ScriptBlock { & shutdown.exe /r /t 20 /c 'Toolbox: Node Setup' | Out-Null }
            Log '    Restart scheduled in 20 seconds ...'
        }
    }
}
finally { if ($s) { Remove-PSSession $s -ErrorAction SilentlyContinue } }
if ($failed -eq 0) { Log '=== Setup finished (no errors) ===' } else { Log "=== Setup finished with $failed error(s) ===" }
Write-Output "::DONE::$failed"
