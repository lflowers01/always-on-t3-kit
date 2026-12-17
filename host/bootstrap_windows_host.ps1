<#
.SYNOPSIS
Idempotent Windows 11 always-on host bootstrap script (DryRun by default).

.DESCRIPTION
Configures AC clamshell lid-close behavior (while preserving battery sleep),
disables AC standby/hibernate and Wi-Fi/USB selective suspend, sets Windows
Update reboot guards, enables Tailscale unattended mode while keeping Funnel
off, locks RDP/SSH strictly to the Tailscale CGNAT/ULA ranges (100.64.0.0/10,
fd7a:115c:a1e0::/48), blocks Public Wi-Fi / non-loopback access to local T3 and
GemProxy ports, registers a windowless Scheduled Task for shelf_watchdog.py
without the 72-hour ExecutionTimeLimit trap, and enables T3 Linked Environments.

Defaults to non-destructive -DryRun mode unless -Apply is explicitly passed.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Apply,
    [bool]$DryRun = (-not $Apply),
    [int]$ProxyPort = 48765,
    [int]$T3Port = 3773,
    [int]$VisualizerPort = 8448,
    [int]$BrowserCdpPort = 9222,
    [int]$PanelOffMinutes = 5,
    [int]$BatteryStartPct = 60,
    [int]$BatteryStopPct = 80,
    [string]$WatchdogTaskName = 'AlwaysOnT3-Watchdog',
    [string]$ConfigPath = '',
    [bool]$EnableTailscaleRdpFirewall = $true,
    [bool]$EnableTailscaleSshFirewall = $true,
    [bool]$EnablePublicWifiHardening = $true,
    [switch]$SkipBatteryGuard,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($WhatIfPreference) { $DryRun = $true }

if (-not $DryRun) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
    if (-not $isAdmin) {
        throw 'Administrator privileges are required to run bootstrap_windows_host.ps1 with -Apply.'
    }
}

$HostDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$KitRoot = Split-Path -Parent $HostDir
$UserHome = $env:USERPROFILE
$LocalApp = $env:LOCALAPPDATA
$ProxyDir = if ($env:EMULATED_ANTIGRAVITY_DIR) { $env:EMULATED_ANTIGRAVITY_DIR } else { Join-Path $LocalApp 'EmulatedAntigravity' }
$T3SettingsPath = Join-Path $UserHome '.t3\userdata\settings.json'

$Actions = New-Object System.Collections.Generic.List[object]

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Description,
        [Parameter(Mandatory = $true)][string]$PreviewCommand,
        [Parameter(Mandatory = $true)][scriptblock]$Execute
    )
    if ($DryRun -or -not $PSCmdlet.ShouldProcess($Id, $Description)) {
        $Actions.Add([PSCustomObject]@{
            id      = $Id
            mode    = 'dry_run'
            summary = $Description
            command = $PreviewCommand
        })
        return
    }
    & $Execute
    $Actions.Add([PSCustomObject]@{
        id      = $Id
        mode    = 'applied'
        summary = $Description
        command = $PreviewCommand
    })
}

# 1. Clamshell lid action & AC sleep/USB/Wi-Fi/panel timeouts
Invoke-Step -Id 'power_clamshell_ac' `
    -Description "Set AC lid-close action to Do Nothing (0), keep DC lid-close at Sleep (1), disable AC standby/hibernate, blank panel at ${PanelOffMinutes} min" `
    -PreviewCommand "powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0; powercfg /setdcvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 1; powercfg /change standby-timeout-ac 0; powercfg /change hibernate-timeout-ac 0; powercfg /change monitor-timeout-ac $PanelOffMinutes" `
    -Execute {
        & powercfg /setacvalueindex SCHEME_CURRENT 4f971e89-eebd-4455-a8de-9e59040e7347 5ca83367-6e45-459f-a27b-476b1d01c936 0 | Out-Null
        & powercfg /setdcvalueindex SCHEME_CURRENT 4f971e89-eebd-4455-a8de-9e59040e7347 5ca83367-6e45-459f-a27b-476b1d01c936 1 | Out-Null
        & powercfg /setacvalueindex SCHEME_CURRENT 2a737441-1930-4402-8d77-b2bebba308a3 48e6b7a6-50f5-4782-a5d4-53bb8f07e226 0 | Out-Null
        & powercfg /setacvalueindex SCHEME_CURRENT 19cbb8fa-5279-450e-9fac-8a3d5fedd0c1 12bbebe6-58d6-4636-95bb-3217ef867c1a 0 | Out-Null
        & powercfg /setacvalueindex SCHEME_CURRENT 238c9fa8-0aad-41ed-83f4-97be242c8f20 7bc4a2f9-d8fc-4469-b07b-33eb785aaca0 0 | Out-Null
        & powercfg /change standby-timeout-ac 0 | Out-Null
        & powercfg /change hibernate-timeout-ac 0 | Out-Null
        & powercfg /change monitor-timeout-ac $PanelOffMinutes | Out-Null
        & powercfg /setactive SCHEME_CURRENT | Out-Null
    }

# 2. Optional laptop battery charge-threshold guard
if (-not $SkipBatteryGuard) {
    Invoke-Step -Id 'battery_charge_threshold' `
        -Description "Configure ${BatteryStartPct}-${BatteryStopPct}% battery charge ceiling when Lenovo PWRMGRV/Vantage keys are present" `
        -PreviewCommand "Set Lenovo PWRMGRV\Data and Commercial Vantage BatteryChargeThreshold (${BatteryStartPct}-${BatteryStopPct}%)" `
        -Execute {
            $pwrmgrPaths = @(
                'HKLM:\SOFTWARE\WOW6432Node\Lenovo\PWRMGRV\Data',
                'HKLM:\SOFTWARE\Lenovo\PWRMGRV\Data'
            )
            $appliedPwrmgr = $false
            foreach ($pKey in $pwrmgrPaths) {
                if (Test-Path $pKey) {
                    Set-ItemProperty -Path $pKey -Name 'ChargeStartControl' -Type DWord -Value 1
                    Set-ItemProperty -Path $pKey -Name 'ChargeStartPercentage' -Type DWord -Value $BatteryStartPct
                    Set-ItemProperty -Path $pKey -Name 'ChargeStopControl' -Type DWord -Value 1
                    Set-ItemProperty -Path $pKey -Name 'ChargeStopPercentage' -Type DWord -Value $BatteryStopPct
                    Set-ItemProperty -Path $pKey -Name 'ChargeStartControl2' -Type DWord -Value 1
                    Set-ItemProperty -Path $pKey -Name 'ChargeStartPercentage2' -Type DWord -Value $BatteryStartPct
                    Set-ItemProperty -Path $pKey -Name 'ChargeStopControl2' -Type DWord -Value 1
                    Set-ItemProperty -Path $pKey -Name 'ChargeStopPercentage2' -Type DWord -Value $BatteryStopPct
                    $appliedPwrmgr = $true
                }
            }
            if ($appliedPwrmgr) {
                $vantagePolicy = 'HKLM:\SOFTWARE\Policies\Lenovo\Commercial Vantage'
                if (-not (Test-Path $vantagePolicy)) { New-Item -Path $vantagePolicy -Force | Out-Null }
                Set-ItemProperty -Path $vantagePolicy -Name 'BatteryChargeThreshold' -Type DWord -Value 1
                Set-ItemProperty -Path $vantagePolicy -Name 'PrimaryBatteryChargeStartThreshold' -Type DWord -Value $BatteryStartPct
                Set-ItemProperty -Path $vantagePolicy -Name 'PrimaryBatteryChargeStopThreshold' -Type DWord -Value $BatteryStopPct
                Set-ItemProperty -Path $vantagePolicy -Name 'SecondaryBatteryChargeStartThreshold' -Type DWord -Value $BatteryStartPct
                Set-ItemProperty -Path $vantagePolicy -Name 'SecondaryBatteryChargeStopThreshold' -Type DWord -Value $BatteryStopPct
            } else {
                Write-Warning 'Lenovo PWRMGRV\Data not found; configure charge threshold in your OEM utility.'
            }
        }
}

# 3. NIC power management guard
Invoke-Step -Id 'nic_power_guard' `
    -Description 'Disable OS power-save sleep on active Wi-Fi and Ethernet adapters' `
    -PreviewCommand 'Get-NetAdapter -Physical | Where-Object Status -eq Up | Disable-NetAdapterPowerManagement -NoRestart' `
    -Execute {
        Get-NetAdapter -Physical -ErrorAction SilentlyContinue |
            Where-Object { $_.Status -eq 'Up' } |
            ForEach-Object { Disable-NetAdapterPowerManagement -Name $_.Name -NoRestart -ErrorAction SilentlyContinue | Out-Null }
    }

# 4. Windows Update surprise-reboot guard
Invoke-Step -Id 'windows_update_reboot_guard' `
    -Description 'Prevent automatic Windows Update reboots while interactive/unattended session is logged on' `
    -PreviewCommand 'Set HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU NoAutoRebootWithLoggedOnUsers=1' `
    -Execute {
        $auKey = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'
        if (-not (Test-Path $auKey)) { New-Item -Path $auKey -Force | Out-Null }
        Set-ItemProperty -Path $auKey -Name 'NoAutoRebootWithLoggedOnUsers' -Type DWord -Value 1
        Remove-ItemProperty -Path $auKey -Name 'AlwaysAutoRebootAtScheduledTime' -ErrorAction SilentlyContinue
    }

# 5. Tailscale unattended mode + Serve-preserving Funnel-off safety check
Invoke-Step -Id 'tailscale_unattended' `
    -Description 'Enable Tailscale unattended daemon mode and ensure Funnel is off per-port without wiping Serve mappings' `
    -PreviewCommand 'tailscale set --unattended; tailscale serve status --json; tailscale funnel --https=443 off; tailscale funnel --http=80 off' `
    -Execute {
        $tsExe = if (Get-Command tailscale -ErrorAction SilentlyContinue) { (Get-Command tailscale).Source } else { Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe' }
        if (-not (Test-Path $tsExe)) { throw 'Tailscale binary not found. Install Tailscale first.' }
        & $tsExe set --unattended | Out-Null
        $serveJsonRaw = (& $tsExe serve status --json 2>&1 | Out-String).Trim()
        $funnelEnabled = $false
        $funnelPorts = New-Object System.Collections.Generic.HashSet[string]
        if ($serveJsonRaw -and $serveJsonRaw.StartsWith('{')) {
            try {
                $serveObj = $serveJsonRaw | ConvertFrom-Json
                if ($serveObj.PSObject.Properties['AllowFunnel'] -and $serveObj.AllowFunnel) {
                    foreach ($prop in $serveObj.AllowFunnel.PSObject.Properties) {
                        if ($prop.Value -eq $true) {
                            $funnelEnabled = $true
                            if ($prop.Name -match ':(\d+)$') { [void]$funnelPorts.Add($Matches[1]) }
                        }
                    }
                }
            } catch {
                Write-Warning "Could not parse tailscale serve status --json: $_"
            }
        }
        $funnelOut = (& $tsExe funnel status 2>&1 | Out-String)
        if ($funnelEnabled -or ($funnelOut -match 'Funnel on')) {
            & $tsExe funnel --https=443 off 2>&1 | Out-Null
            & $tsExe funnel --http=80 off 2>&1 | Out-Null
            foreach ($fp in $funnelPorts) {
                if ($fp -ne '443' -and $fp -ne '80') {
                    & $tsExe funnel "--https=$fp" off 2>&1 | Out-Null
                }
            }
        }
    }

# 6. OpenSSH Server key-only hardening (when sshd is installed)
Invoke-Step -Id 'openssh_server_hardening' `
    -Description 'When sshd exists, ensure Automatic+Running, enforce PasswordAuthentication no, and sync administrators_authorized_keys ACLs' `
    -PreviewCommand 'Set-Service sshd Automatic; enforce PasswordAuthentication no; sync C:\ProgramData\ssh\administrators_authorized_keys + icacls' `
    -Execute {
        $sshdSvc = Get-Service -Name 'sshd' -ErrorAction SilentlyContinue
        if ($sshdSvc) {
            Set-Service -Name 'sshd' -StartupType Automatic
            if ($sshdSvc.Status -ne 'Running') {
                Start-Service -Name 'sshd'
            }
            $sshdCfg = 'C:\ProgramData\ssh\sshd_config'
            if (Test-Path $sshdCfg) {
                $cfgText = Get-Content -Path $sshdCfg -Raw -Encoding UTF8
                $updated = $cfgText
                if ($updated -match '(?m)^\s*#?\s*PasswordAuthentication\s+.*$') {
                    $updated = [regex]::Replace($updated, '(?m)^\s*#?\s*PasswordAuthentication\s+.*$', 'PasswordAuthentication no')
                } else {
                    $updated = $updated.TrimEnd() + "`r`nPasswordAuthentication no`r`n"
                }
                if ($updated -match '(?m)^\s*#?\s*PubkeyAuthentication\s+.*$') {
                    $updated = [regex]::Replace($updated, '(?m)^\s*#?\s*PubkeyAuthentication\s+.*$', 'PubkeyAuthentication yes')
                } else {
                    $updated = $updated.TrimEnd() + "`r`nPubkeyAuthentication yes`r`n"
                }
                if ($updated -ne $cfgText) {
                    Copy-Item -Path $sshdCfg -Destination ($sshdCfg + '.bak-always-on-t3') -Force
                    Set-Content -Path $sshdCfg -Value $updated -Encoding UTF8
                    Restart-Service -Name 'sshd'
                }
            }
            $userAuthKeys = Join-Path $UserHome '.ssh\authorized_keys'
            $adminAuthKeys = 'C:\ProgramData\ssh\administrators_authorized_keys'
            if (Test-Path $userAuthKeys) {
                Copy-Item -Path $userAuthKeys -Destination $adminAuthKeys -Force
                & icacls $adminAuthKeys /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
            }
        }
    }

# 7. Tailscale + Public Wi-Fi firewall lockdown
$nonTailnetV4 = @(
    '0.0.0.0-99.255.255.255',
    '100.0.0.0-100.63.255.255',
    '100.128.0.0-126.255.255.255',
    '128.0.0.0-255.255.255.255'
)
$nonTailnetV6 = @(
    '::-::0',
    '::2-fd7a:115c:a1df:ffff:ffff:ffff:ffff:ffff',
    'fd7a:115c:a1e1::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'
)

Invoke-Step -Id 'firewall_tailnet_lockdown' `
    -Description "Block non-loopback/non-Tailscale IPv4+IPv6 inbound TCP on $T3Port, $ProxyPort, $VisualizerPort, $BrowserCdpPort across Public/Private/Domain, and scope RDP/SSH strictly to Tailscale (100.64.0.0/10, fd7a:115c:a1e0::/48)" `
    -PreviewCommand "New-NetFirewallRule AlwaysOnT3-Block-External-GemProxy/T3Server/Visualizer/BrowserCDP(-v6), AlwaysOnT3-Allow-Tailscale-RDP/SSH" `
    -Execute {
        if ($EnablePublicWifiHardening) {
            $blockedServices = @(
                @{ Name = 'AlwaysOnT3-Block-External-GemProxy'; Display = 'Always-On T3: Block External GemProxy'; Port = $ProxyPort },
                @{ Name = 'AlwaysOnT3-Block-Public-T3Server'; Display = 'Always-On T3: Block External T3 Server'; Port = $T3Port },
                @{ Name = 'AlwaysOnT3-Block-External-Visualizer'; Display = 'Always-On T3: Block External Visualizer'; Port = $VisualizerPort },
                @{ Name = 'AlwaysOnT3-Block-External-BrowserCDP'; Display = 'Always-On T3: Block External Browser CDP'; Port = $BrowserCdpPort }
            )
            foreach ($svc in $blockedServices) {
                if (-not (Get-NetFirewallRule -Name $svc.Name -ErrorAction SilentlyContinue)) {
                    New-NetFirewallRule -Name $svc.Name `
                        -DisplayName $svc.Display `
                        -Direction Inbound -Action Block -Protocol TCP -LocalPort $svc.Port `
                        -Profile Public,Private,Domain -InterfaceType Any -RemoteAddress $nonTailnetV4 | Out-Null
                }
                $v6Name = "$($svc.Name)-v6"
                if (-not (Get-NetFirewallRule -Name $v6Name -ErrorAction SilentlyContinue)) {
                    New-NetFirewallRule -Name $v6Name `
                        -DisplayName "$($svc.Display) (IPv6)" `
                        -Direction Inbound -Action Block -Protocol TCP -LocalPort $svc.Port `
                        -Profile Public,Private,Domain -InterfaceType Any -RemoteAddress $nonTailnetV6 | Out-Null
                }
            }
        }
        if ($EnableTailscaleRdpFirewall) {
            if (-not (Get-NetFirewallRule -Name 'AlwaysOnT3-Allow-Tailscale-RDP' -ErrorAction SilentlyContinue)) {
                New-NetFirewallRule -Name 'AlwaysOnT3-Allow-Tailscale-RDP' `
                    -DisplayName 'Always-On T3: Allow RDP from Tailscale Only' `
                    -Direction Inbound -Action Allow -Protocol TCP -LocalPort 3389 `
                    -RemoteAddress '100.64.0.0/10','fd7a:115c:a1e0::/48' | Out-Null
            }
            Disable-NetFirewallRule -Name 'RemoteDesktop-UserMode-In-TCP' -ErrorAction SilentlyContinue | Out-Null
            Disable-NetFirewallRule -Name 'RemoteDesktop-UserMode-In-UDP' -ErrorAction SilentlyContinue | Out-Null
        }
        if ($EnableTailscaleSshFirewall) {
            if (-not (Get-NetFirewallRule -Name 'AlwaysOnT3-Allow-Tailscale-SSH' -ErrorAction SilentlyContinue)) {
                New-NetFirewallRule -Name 'AlwaysOnT3-Allow-Tailscale-SSH' `
                    -DisplayName 'Always-On T3: Allow SSH from Tailscale Only' `
                    -Direction Inbound -Action Allow -Protocol TCP -LocalPort 22 `
                    -RemoteAddress '100.64.0.0/10','fd7a:115c:a1e0::/48' | Out-Null
            }
            Disable-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Out-Null
        }
    }

# 8. Windowless Scheduled Task for shelf_watchdog.py (zero 72h ExecutionTimeLimit trap)
Invoke-Step -Id 'scheduled_task_watchdog' `
    -Description "Register idempotent Logon Scheduled Task '$WatchdogTaskName' for host/shelf_watchdog.py via pythonw.exe with zero ExecutionTimeLimit" `
    -PreviewCommand "Register-ScheduledTask -TaskName '$WatchdogTaskName' (pythonw.exe host/shelf_watchdog.py --daemon --apply --auto-restart-proxy --keep-awake --port $ProxyPort)" `
    -Execute {
        $pyCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
        $pyExe = if ($pyCmd) { $pyCmd.Source } else { (Get-Command python.exe).Source }
        $wdScript = Join-Path $HostDir 'shelf_watchdog.py'
        $cfgArg = if ($ConfigPath) { " --config `"$ConfigPath`"" } else { '' }
        $argStr = "`"$wdScript`" --daemon --apply --auto-restart-proxy --keep-awake --port $ProxyPort$cfgArg"
        $action = New-ScheduledTaskAction -Execute $pyExe -Argument $argStr -WorkingDirectory $KitRoot
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 3 `
            -RestartInterval (New-TimeSpan -Minutes 2) `
            -MultipleInstances IgnoreNew `
            -Hidden
        Register-ScheduledTask -TaskName $WatchdogTaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    }

# 9. T3 Code Linked Environments + existing Emulated Antigravity readiness
Invoke-Step -Id 't3_linked_environments' `
    -Description 'Wire existing Emulated Antigravity (if installed) and set linkedEnvironmentsEnabled=true in ~/.t3/userdata/settings.json' `
    -PreviewCommand 'python gemproxy.py setup-t3 (if present); set linkedEnvironmentsEnabled=true in ~/.t3/userdata/settings.json' `
    -Execute {
        $gemPy = Join-Path $ProxyDir 'gemproxy.py'
        if (Test-Path $gemPy) {
            & python -I -B $gemPy setup-t3 | Out-Null
        }
        if (Test-Path $T3SettingsPath) {
            Copy-Item -Path $T3SettingsPath -Destination ($T3SettingsPath + '.bak-always-on-t3') -Force
            $cfg = Get-Content -Path $T3SettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $cfg | Add-Member -MemberType NoteProperty -Name 'linkedEnvironmentsEnabled' -Value $true -Force
            $cfg | ConvertTo-Json -Depth 16 | Set-Content -Path $T3SettingsPath -Encoding UTF8
        }
    }

$Report = [PSCustomObject]@{
    platform    = 'windows'
    dry_run     = [bool]$DryRun
    proxy_port  = $ProxyPort
    t3_port     = $T3Port
    step_count  = $Actions.Count
    steps       = $Actions
}

if ($Json) {
    $Report | ConvertTo-Json -Depth 6
} else {
    $modeTag = if ($DryRun) { 'DRY-RUN' } else { 'APPLIED' }
    Write-Output "[bootstrap_windows_host:$modeTag] steps=$($Actions.Count) proxy_port=$ProxyPort t3_port=$T3Port"
    foreach ($item in $Actions) {
        Write-Output "  - [$($item.mode)] $($item.id): $($item.summary)"
    }
}
