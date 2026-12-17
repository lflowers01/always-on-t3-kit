<#
.SYNOPSIS
    Registers and starts the always-on headless AlwaysOnT3-Visualizer Windows Scheduled Task.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "AlwaysOnT3-Visualizer",
    [int]$Port = 8448,
    [string]$WorkDir = (Split-Path -Parent $PSScriptRoot),
    [string]$ConfigPath = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$pythonExe = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonExe -and $env:LOCALAPPDATA) {
    $localPyRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path $localPyRoot) {
        $pythonExe = Get-ChildItem -Path $localPyRoot -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object { Join-Path $_.FullName "pythonw.exe" } |
            Where-Object { Test-Path $_ } |
            Select-Object -First 1
    }
}
if (-not $pythonExe) {
    $pythonExe = (Get-Command python -ErrorAction Stop).Source
}

$serverPy = Join-Path $WorkDir "server.py"
if (-not (Test-Path $serverPy)) {
    throw "server.py not found at $serverPy"
}

$argList = "-I -B `"$serverPy`" --port $Port"
if ($ConfigPath) {
    $argList += " --config `"$ConfigPath`""
}

$description = "Always-on headless Agent Tree Visualizer read-only dashboard on Tailscale/loopback :$Port"

if ($DryRun) {
    [pscustomobject]@{
        ok               = $true
        dry_run          = $true
        task_name        = $TaskName
        python_exe       = $pythonExe
        arguments        = $argList
        working_dir      = $WorkDir
        config_path      = $(if ($ConfigPath) { $ConfigPath } else { $null })
        port             = $Port
        run_level        = "Limited"
        triggers         = @("AtLogOn", "AtStartup")
        description      = $description
    } | ConvertTo-Json -Depth 4
    exit 0
}

$action = New-ScheduledTaskAction `
    -Execute $pythonExe `
    -Argument $argList `
    -WorkingDirectory $WorkDir

$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$bootTrigger = New-ScheduledTaskTrigger -AtStartup

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

$s4uPrincipal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited
$interactivePrincipal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing -and $existing.State -eq "Running") {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    for ($w = 0; $w -lt 25; $w++) {
        Start-Sleep -Milliseconds 200
        $stillListening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if (-not $stillListening) { break }
    }
}
$portBusy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($portBusy) {
    throw "Port $Port is still bound by PID(s) $(($portBusy.OwningProcess | Select-Object -Unique) -join ', ') before starting $TaskName."
}

$registeredTriggers = @("AtLogOn", "AtStartup")
$bootTriggerStatus = "registered"

$logonTypeUsed = "S4U"
try {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger @($logonTrigger, $bootTrigger) `
        -Settings $settings `
        -Principal $s4uPrincipal `
        -Description $description `
        -Force | Out-Null
} catch {
    $bootTriggerStatus = "fallback_logon_only_non_elevated: $($_.Exception.Message)"
    $registeredTriggers = @("AtLogOn")
    $logonTypeUsed = "Interactive"
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger $logonTrigger `
        -Settings $settings `
        -Principal $interactivePrincipal `
        -Description $description `
        -Force | Out-Null
}

Start-ScheduledTask -TaskName $TaskName

$healthy = $false
$healthResp = $null
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 300
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
        if ($resp.ok -eq $true -and $resp.service -eq "agent-tree-visualizer") {
            $healthy = $true
            $healthResp = $resp
            break
        }
    } catch {
        # wait for startup
    }
}

if (-not $healthy) {
    throw "Scheduled task $TaskName started, but http://127.0.0.1:$Port/health did not respond healthy."
}

$tailscaleUrl = $null
if ($healthResp -and $healthResp.hosts) {
    $tsHost = $healthResp.hosts | Where-Object { $_ -match '^100\.' } | Select-Object -First 1
    if ($tsHost) {
        $tailscaleUrl = "http://${tsHost}:$Port/"
    }
}

$task = Get-ScheduledTask -TaskName $TaskName
$info = Get-ScheduledTaskInfo -TaskName $TaskName
[pscustomobject]@{
    ok                  = $true
    task_name           = $TaskName
    state               = [string]$task.State
    python_exe          = $pythonExe
    execution_limit     = [string]$task.Settings.ExecutionTimeLimit
    restart_count       = $task.Settings.RestartCount
    triggers            = $registeredTriggers
    logon_type          = $logonTypeUsed
    boot_trigger_status = $bootTriggerStatus
    last_run_time       = [string]$info.LastRunTime
    last_task_result    = $info.LastTaskResult
    health_loopback     = "http://127.0.0.1:$Port/health"
    tailscale_url       = $tailscaleUrl
} | ConvertTo-Json -Depth 4
