<#
.SYNOPSIS
Idempotently installs and starts the headless T3 Code server Windows Scheduled Task.
Defaults to non-destructive -DryRun mode unless -Apply is explicitly passed.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Apply,
    [bool]$DryRun = (-not $Apply),
    [string]$T3Home = (Join-Path $env:USERPROFILE '.t3'),
    [string]$T3Exe = '',
    [string]$HostAddress = '127.0.0.1',
    [int]$Port = 3773,
    [string]$TaskName = 'AlwaysOnT3-Server',
    [string]$EnvironmentName = $env:COMPUTERNAME,
    [string]$UserId = $env:USERNAME,
    [switch]$EnableTailscaleServe,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($WhatIfPreference) { $DryRun = $true }

function Assert-NoBatchMetachars {
    param([string]$Name, [string]$Value)
    if ($null -ne $Value -and $Value -match '[&|<>%\^"\r\n]') {
        throw "Parameter -$Name contains disallowed batch metacharacters."
    }
}

function Test-AllowedHostAddress {
    param([string]$Address)
    if ([string]::IsNullOrWhiteSpace($Address)) { return $false }
    $trimmed = $Address.Trim()
    if ($trimmed.ToLowerInvariant() -in @('127.0.0.1', '::1', 'localhost')) {
        return $true
    }
    $ip = $null
    if ([System.Net.IPAddress]::TryParse($trimmed, [ref]$ip)) {
        if ($ip.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork) {
            $bytes = $ip.GetAddressBytes()
            # Tailscale CGNAT: 100.64.0.0/10
            if ($bytes[0] -eq 100 -and $bytes[1] -ge 64 -and $bytes[1] -le 127) {
                return $true
            }
        }
    }
    return $false
}

Assert-NoBatchMetachars -Name 'T3Home' -Value $T3Home
Assert-NoBatchMetachars -Name 'HostAddress' -Value $HostAddress
Assert-NoBatchMetachars -Name 'TaskName' -Value $TaskName
if ($T3Exe) { Assert-NoBatchMetachars -Name 'T3Exe' -Value $T3Exe }

if (-not (Test-AllowedHostAddress -Address $HostAddress)) {
    throw "Invalid -HostAddress '$HostAddress': must be loopback (127.0.0.1, ::1, localhost) or Tailscale CGNAT (100.64.0.0/10)."
}

function Resolve-T3Binary {
    param([string]$HomeDir, [string]$ExplicitExe)
    if ($ExplicitExe) { return $ExplicitExe }
    $cliCandidates = Get-ChildItem -Path (Join-Path $HomeDir 'cli-*') -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ChildItem -Path (Join-Path $_.FullName 't3-*-win32-x64\t3.exe') -File -ErrorAction SilentlyContinue } |
        Sort-Object LastWriteTime -Descending
    if ($cliCandidates) { return $cliCandidates[0].FullName }
    $shim = Join-Path $HomeDir 'bin\t3.cmd'
    if (Test-Path $shim) { return $shim }
    $cmd = Get-Command t3 -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return 't3'
}

$binDir = Join-Path $T3Home 'bin'
$t3Cmd = Join-Path $binDir 't3.cmd'
$runnerCmd = Join-Path $binDir 'run-t3-server.cmd'
$logFile = Join-Path $T3Home 't3-server.log'
$resolvedExe = Resolve-T3Binary -HomeDir $T3Home -ExplicitExe $T3Exe

$extraArgs = if ($EnableTailscaleServe) { '--tailscale-serve' } else { '' }
$runnerContent = @"
@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "T3CODE_HOME=$T3Home"
set "T3CODE_CLI_PATH=$t3Cmd"
$(if ($EnableTailscaleServe) { 'set "T3CODE_TAILSCALE_SERVE=1"' } else { 'rem T3CODE_TAILSCALE_SERVE disabled' })
"$resolvedExe" serve --host "$HostAddress" --port "$Port" --no-browser $extraArgs >> "$logFile" 2>&1
"@

$steps = New-Object System.Collections.Generic.List[object]

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Summary,
        [Parameter(Mandatory = $true)][scriptblock]$Execute
    )
    if ($DryRun -or -not $PSCmdlet.ShouldProcess($Id, $Summary)) {
        $steps.Add([PSCustomObject]@{ id = $Id; mode = 'dry_run'; summary = $Summary })
        return
    }
    & $Execute
    $steps.Add([PSCustomObject]@{ id = $Id; mode = 'applied'; summary = $Summary })
}

Invoke-Step -Id 'write_runner_cmd' -Summary "Write headless T3 runner to $runnerCmd" -Execute {
    if (-not (Test-Path $binDir)) { New-Item -Path $binDir -ItemType Directory -Force | Out-Null }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($runnerCmd, $runnerContent, $utf8NoBom)
}

Invoke-Step -Id 'register_t3_server_task' -Summary "Register Scheduled Task '$TaskName' for $UserId (AtStartup + AtLogOn, zero ExecutionTimeLimit)" -Execute {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    $action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$runnerCmd`""
    $triggers = @(
        (New-ScheduledTaskTrigger -AtStartup),
        (New-ScheduledTaskTrigger -AtLogOn -User $UserId)
    )
    $principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType S4U -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew `
        -Hidden
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings | Out-Null
    Start-ScheduledTask -TaskName $TaskName
}

$listening = $false
Invoke-Step -Id 'verify_t3_listening' -Summary "Verify TCP ${HostAddress}:${Port} is listening" -Execute {
    $probeHost = $HostAddress
    for ($i = 0; $i -lt 30; $i++) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $iar = $client.BeginConnect($probeHost, $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(500) -and $client.Connected) {
                $script:listening = $true
                $client.EndConnect($iar)
                break
            }
        } catch {
        } finally {
            $client.Dispose()
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $script:listening) {
        throw "T3 server did not start listening on ${probeHost}:${Port}. Check $logFile"
    }
}

if ($EnvironmentName) {
    Invoke-Step -Id 'set_environment_name' -Summary "Set T3 Linked Environment name to '$EnvironmentName'" -Execute {
        if (Test-Path $t3Cmd) {
            $env:T3CODE_HOME = $T3Home
            & $t3Cmd environment name $EnvironmentName | Out-Null
        }
    }
}

if ($EnableTailscaleServe) {
    Invoke-Step -Id 'tailscale_serve_https' -Summary "Expose http://127.0.0.1:${Port} on tailnet HTTPS :443 (Funnel off)" -Execute {
        $tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
        if (-not $tsCmd) { throw 'Tailscale binary not found on PATH.' }
        & $tsCmd.Source serve --bg --https=443 "http://127.0.0.1:${Port}" | Out-Null
    }
}

$report = [PSCustomObject]@{
    dry_run          = [bool]$DryRun
    task_name        = $TaskName
    t3_home          = $T3Home
    t3_exe           = $resolvedExe
    runner_cmd       = $runnerCmd
    host             = $HostAddress
    port             = $Port
    environment_name = $EnvironmentName
    listening        = $listening
    steps            = $steps
}

if ($Json) {
    $report | ConvertTo-Json -Depth 6
} else {
    $modeTag = if ($DryRun) { 'DRY-RUN' } else { 'APPLIED' }
    Write-Output "[setup_t3_server:$modeTag] task=$TaskName port=$Port steps=$($steps.Count)"
    foreach ($s in $steps) {
        Write-Output "  - [$($s.mode)] $($s.id): $($s.summary)"
    }
}
