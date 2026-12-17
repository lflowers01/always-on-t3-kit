<#
.SYNOPSIS
Interactive or non-interactive setup wizard for always-on-t3-kit.

.DESCRIPTION
Configures either:
  - always-on-server: headless T3 server Scheduled Task, RAM/proxy watchdog,
    UI idle-retire daemon, clamshell lid-close/power config, optional battery
    guard, and Tailscale + Public Wi-Fi firewall hardening.
  - desktop-app: control plane config, rendered workspace templates, skills pack,
    and optional visualizer/browser without headless server daemons.

Auto-detects an existing emulated-antigravity (gemproxy) installation without
bundling or auto-installing it.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('always-on-server', 'desktop-app')]
    [string]$Mode = 'always-on-server',
    [string]$OperatorName = '',
    [string]$OperatorHandle = '',
    [string]$HostName = '',
    [string]$WorkspaceRoot = '',
    [string]$GemproxyUrl = 'http://127.0.0.1:48765',
    [string]$TailscaleIp = '',
    [string]$NtfyUrl = '',
    [int]$Port = 0,
    [string]$TaskName = '',
    [switch]$InstallSkills,
    [switch]$EnableVisualizer,
    [switch]$SkipVisualizer,
    [switch]$EnableBrowser,
    [switch]$EnableBatteryGuard,
    [switch]$ConfigureFirewall,
    [switch]$NonInteractive,
    [switch]$DryRun,
    [string]$ConfigPath = '',
    [switch]$Force,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($WhatIfPreference) { $DryRun = $true }

$KitRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$UserHome = $env:USERPROFILE
$LocalApp = $env:LOCALAPPDATA

function Read-WithDefault {
    param([string]$Prompt, [string]$Default)
    if ($NonInteractive) { return $Default }
    $val = Read-Host "$Prompt [$Default]"
    if ([string]::IsNullOrWhiteSpace($val)) { return $Default }
    return $val.Trim()
}

function Read-YesNo {
    param([string]$Prompt, [bool]$Default)
    if ($NonInteractive) { return $Default }
    $hint = if ($Default) { 'Y/n' } else { 'y/N' }
    $val = Read-Host "$Prompt ($hint)"
    if ([string]::IsNullOrWhiteSpace($val)) { return $Default }
    return ($val.Trim().ToLowerInvariant() -in @('y', 'yes', '1', 'true'))
}

function ConvertTo-TomlEscaped {
    param([string]$Value)
    $v = if ($null -eq $Value) { '' } else { $Value }
    $v = $v.Replace('\', '\\').Replace('"', '\"')
    return '"' + $v + '"'
}

function Read-ExistingTomlConfig {
    param([string]$Path)
    $sections = @{}
    if (-not $Path -or -not (Test-Path $Path)) { return $sections }
    $lines = Get-Content -Path $Path -Encoding UTF8
    $currentSection = ''
    $i = 0
    while ($i -lt $lines.Count) {
        $line = $lines[$i]
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) {
            $i++
            continue
        }
        if ($trimmed -match '^\[([^\]]+)\]\s*$') {
            $currentSection = $Matches[1].Trim()
            if (-not $sections.ContainsKey($currentSection)) {
                $sections[$currentSection] = @{}
            }
            $i++
            continue
        }
        if ($currentSection -and $trimmed -match '^([A-Za-z0-9_]+)\s*=\s*(.*)$') {
            $key = $Matches[1]
            $val = $Matches[2].Trim()
            if ($val.StartsWith('[') -and -not $val.EndsWith(']')) {
                $buf = New-Object System.Collections.Generic.List[string]
                $buf.Add($val)
                $i++
                while ($i -lt $lines.Count) {
                    $nextLine = $lines[$i]
                    $buf.Add($nextLine)
                    if ($nextLine.Trim().EndsWith(']')) { break }
                    $i++
                }
                $val = ($buf -join "`n")
            }
            $sections[$currentSection][$key] = $val
        }
        $i++
    }
    return $sections
}

function Get-ExistingTomlRaw {
    param([hashtable]$Cfg, [string]$Section, [string]$Key, [string]$Fallback)
    if ($Cfg.ContainsKey($Section) -and $Cfg[$Section].ContainsKey($Key)) {
        return [string]$Cfg[$Section][$Key]
    }
    return $Fallback
}

function Get-ExistingTomlString {
    param([hashtable]$Cfg, [string]$Section, [string]$Key, [string]$Fallback)
    if ($Cfg.ContainsKey($Section) -and $Cfg[$Section].ContainsKey($Key)) {
        $raw = [string]$Cfg[$Section][$Key]
        if ($raw.Length -ge 2 -and $raw.StartsWith('"') -and $raw.EndsWith('"')) {
            $inner = $raw.Substring(1, $raw.Length - 2)
            return $inner.Replace('\"', '"').Replace('\\', '\')
        }
        if ($raw.Length -ge 2 -and $raw.StartsWith("'") -and $raw.EndsWith("'")) {
            return $raw.Substring(1, $raw.Length - 2)
        }
        return $raw
    }
    return $Fallback
}

function Get-ExistingTomlInt {
    param([hashtable]$Cfg, [string]$Section, [string]$Key, [int]$Fallback)
    if ($Cfg.ContainsKey($Section) -and $Cfg[$Section].ContainsKey($Key)) {
        $parsed = 0
        if ([int]::TryParse([string]$Cfg[$Section][$Key], [ref]$parsed)) {
            return $parsed
        }
    }
    return $Fallback
}

function Get-ExistingTomlBool {
    param([hashtable]$Cfg, [string]$Section, [string]$Key, [bool]$Fallback)
    if ($Cfg.ContainsKey($Section) -and $Cfg[$Section].ContainsKey($Key)) {
        $raw = ([string]$Cfg[$Section][$Key]).Trim().ToLowerInvariant()
        if ($raw -eq 'true') { return $true }
        if ($raw -eq 'false') { return $false }
    }
    return $Fallback
}

$ConfigPath = if ($ConfigPath) { $ConfigPath } else { Join-Path $UserHome '.always-on-t3\config.toml' }
$existingCfg = if (-not $Force -and (Test-Path $ConfigPath)) { Read-ExistingTomlConfig -Path $ConfigPath } else { @{} }

if (-not $PSBoundParameters.ContainsKey('Mode')) {
    $existingMode = Get-ExistingTomlString -Cfg $existingCfg -Section 'kit' -Key 'mode' -Fallback $Mode
    if ($existingMode -in @('always-on-server', 'desktop-app')) {
        $Mode = $existingMode
    }
    if (-not $NonInteractive) {
        while ($true) {
            $modeInput = (Read-WithDefault -Prompt 'Setup mode (always-on-server | desktop-app)' -Default $Mode).ToLowerInvariant()
            if ($modeInput -in @('always-on-server', 'server')) {
                $Mode = 'always-on-server'
                break
            }
            if ($modeInput -in @('desktop-app', 'desktop')) {
                $Mode = 'desktop-app'
                break
            }
            Write-Warning "Invalid setup mode '$modeInput'. Enter 'always-on-server' (or 'server') or 'desktop-app' (or 'desktop')."
        }
    }
}

$existingOperator = Get-ExistingTomlString -Cfg $existingCfg -Section 'kit' -Key 'operator_name' -Fallback ''
$defaultOperator = if ($OperatorName) { $OperatorName } elseif ($existingOperator) { $existingOperator } else { 'Operator' }
$existingHandle = Get-ExistingTomlString -Cfg $existingCfg -Section 'kit' -Key 'operator_handle' -Fallback ''
$defaultHandle = if ($OperatorHandle) { $OperatorHandle } elseif ($existingHandle) { $existingHandle } else { ($defaultOperator.ToLowerInvariant() -replace '[^a-z0-9_-]', '') }
if (-not $defaultHandle) { $defaultHandle = 'operator' }
$existingHost = Get-ExistingTomlString -Cfg $existingCfg -Section 'kit' -Key 'host_name' -Fallback ''
$defaultHost = if ($HostName) { $HostName } elseif ($existingHost) { $existingHost } elseif ($env:COMPUTERNAME) { $env:COMPUTERNAME } else { 'my-t3-host' }
$existingWorkspace = Get-ExistingTomlString -Cfg $existingCfg -Section 'kit' -Key 'workspace_root' -Fallback ''
$defaultWorkspace = if ($WorkspaceRoot) { $WorkspaceRoot } elseif ($existingWorkspace) { $existingWorkspace } else { Join-Path $UserHome 'work' }
$defaultGemproxy = Get-ExistingTomlString -Cfg $existingCfg -Section 'connector' -Key 'gemproxy_url' -Fallback $GemproxyUrl
$defaultTailscaleIp = Get-ExistingTomlString -Cfg $existingCfg -Section 'network' -Key 'tailscale_ip' -Fallback $TailscaleIp
$defaultNtfyUrl = Get-ExistingTomlString -Cfg $existingCfg -Section 'notifications' -Key 'ntfy_url' -Fallback $NtfyUrl

$OperatorName = if ($PSBoundParameters.ContainsKey('OperatorName')) { $OperatorName } else { Read-WithDefault -Prompt 'Operator display name' -Default $defaultOperator }
$OperatorHandle = if ($PSBoundParameters.ContainsKey('OperatorHandle')) { $OperatorHandle } else { Read-WithDefault -Prompt 'Operator handle' -Default $defaultHandle }
$HostName = if ($PSBoundParameters.ContainsKey('HostName')) { $HostName } else { Read-WithDefault -Prompt 'Host name' -Default $defaultHost }
$WorkspaceRoot = if ($PSBoundParameters.ContainsKey('WorkspaceRoot')) { $WorkspaceRoot } else { Read-WithDefault -Prompt 'Workspace root directory' -Default $defaultWorkspace }
$GemproxyUrl = if ($PSBoundParameters.ContainsKey('GemproxyUrl')) { $GemproxyUrl } else { Read-WithDefault -Prompt 'GemProxy URL' -Default $defaultGemproxy }
$TailscaleIp = if ($PSBoundParameters.ContainsKey('TailscaleIp')) { $TailscaleIp } else { Read-WithDefault -Prompt 'Tailscale IPv4 (optional)' -Default $defaultTailscaleIp }
$NtfyUrl = if ($PSBoundParameters.ContainsKey('NtfyUrl')) { $NtfyUrl } else { Read-WithDefault -Prompt 'ntfy notification URL (optional)' -Default $defaultNtfyUrl }

$doInstallSkills = if ($PSBoundParameters.ContainsKey('InstallSkills')) { [bool]$InstallSkills } else { Read-YesNo -Prompt 'Install skills pack into ~/.agents/skills?' -Default $true }
if ($SkipVisualizer) {
    $doVisualizer = $false
} elseif ($PSBoundParameters.ContainsKey('EnableVisualizer')) {
    $doVisualizer = [bool]$EnableVisualizer
} elseif ($Mode -eq 'desktop-app') {
    $doVisualizer = if ($NonInteractive) { $false } else { Read-YesNo -Prompt 'Enable live swarm visualizer?' -Default $false }
} else {
    $defaultVis = Get-ExistingTomlBool -Cfg $existingCfg -Section 'visualizer' -Key 'enabled' -Fallback $true
    $doVisualizer = Read-YesNo -Prompt 'Enable live swarm visualizer?' -Default $defaultVis
}

$defaultBrowser = Get-ExistingTomlBool -Cfg $existingCfg -Section 'browser' -Key 'enabled' -Fallback $false
$doBrowser = if ($PSBoundParameters.ContainsKey('EnableBrowser')) { [bool]$EnableBrowser } else { Read-YesNo -Prompt 'Enable persistent CDP browser?' -Default $defaultBrowser }
$doFirewall = if ($PSBoundParameters.ContainsKey('ConfigureFirewall')) { [bool]$ConfigureFirewall } else {
    if ($Mode -eq 'always-on-server') { Read-YesNo -Prompt 'Configure Tailscale + Public Wi-Fi firewall rules?' -Default $true } else { $false }
}

# Preserved section values from existing config.toml (unless -Force)
$t3DataDir = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'data_dir' -Fallback '~/.t3/userdata'
$t3StateDb = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'state_db' -Fallback '~/.t3/userdata/statev2.sqlite'
$t3EnvIdPath = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'env_id_path' -Fallback '~/.t3/userdata/environment-id'
$existingT3Port = Get-ExistingTomlInt -Cfg $existingCfg -Section 't3' -Key 'server_port' -Fallback 3773
$t3ServerPort = if ($PSBoundParameters.ContainsKey('Port') -and $Port -gt 0) { $Port } else { $existingT3Port }
$defaultServerUrl = "http://127.0.0.1:$t3ServerPort"
$t3ServerUrl = if ($PSBoundParameters.ContainsKey('Port') -and $Port -gt 0) { $defaultServerUrl } else { Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'server_url' -Fallback $defaultServerUrl }
$t3RunnerCmd = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'runner_cmd' -Fallback '~/.t3/bin/run-t3-server.cmd'
$existingServerTask = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'server_task_name' -Fallback 'AlwaysOnT3-Server'
$t3ServerTaskName = if ($PSBoundParameters.ContainsKey('TaskName') -and $TaskName) { $TaskName } else { $existingServerTask }
$watchdogTaskName = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'watchdog_task_name' -Fallback 'AlwaysOnT3-Watchdog'
$uiRetireTaskName = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'ui_retire_task_name' -Fallback 'AlwaysOnT3-UiIdleRetire'
$alertThreadId = Get-ExistingTomlString -Cfg $existingCfg -Section 't3' -Key 'alert_thread_id' -Fallback ''

$providerName = Get-ExistingTomlString -Cfg $existingCfg -Section 'connector' -Key 'provider_name' -Fallback 'emulated_antigravity'
$gemproxyFastUrl = Get-ExistingTomlString -Cfg $existingCfg -Section 'connector' -Key 'gemproxy_fast_url' -Fallback ''
$defaultConnectorDir = if ($env:EMULATED_ANTIGRAVITY_DIR) { $env:EMULATED_ANTIGRAVITY_DIR } else { Join-Path $LocalApp 'EmulatedAntigravity' }
$connectorDir = Get-ExistingTomlString -Cfg $existingCfg -Section 'connector' -Key 'install_dir' -Fallback $defaultConnectorDir

$magicDns = Get-ExistingTomlString -Cfg $existingCfg -Section 'network' -Key 'magic_dns' -Fallback ''

$peerName = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'name' -Fallback ''
$peerHost = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'host' -Fallback ''
$peerUser = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'user' -Fallback ''
$peerSshKey = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'ssh_key' -Fallback ''
$peerRemoteSyncRoot = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'remote_sync_root' -Fallback ''
$peerRemoteStateDb = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'remote_state_db' -Fallback ''
$peerRemoteEnvIdPath = Get-ExistingTomlString -Cfg $existingCfg -Section 'peer' -Key 'remote_env_id_path' -Fallback ''

$browserCdpPort = Get-ExistingTomlInt -Cfg $existingCfg -Section 'browser' -Key 'cdp_port' -Fallback 9222
$browserRootDir = Get-ExistingTomlString -Cfg $existingCfg -Section 'browser' -Key 'root_dir' -Fallback ((Join-Path $KitRoot 'browser') -replace '\\', '/')

$visualizerPort = Get-ExistingTomlInt -Cfg $existingCfg -Section 'visualizer' -Key 'port' -Fallback 8448
$visualizerTaskName = Get-ExistingTomlString -Cfg $existingCfg -Section 'visualizer' -Key 'task_name' -Fallback 'AlwaysOnT3-Visualizer'
$masterRootThreadId = Get-ExistingTomlString -Cfg $existingCfg -Section 'visualizer' -Key 'master_root_thread_id' -Fallback ''

$defaultProtectedPatterns = @"
[
  "do not disturb",
  "do_not_disturb",
  "pinned",
]
"@
$protectedPatternsRaw = Get-ExistingTomlRaw -Cfg $existingCfg -Section 'guards' -Key 'protected_title_patterns' -Fallback $defaultProtectedPatterns
$extraDiskPathsRaw = Get-ExistingTomlRaw -Cfg $existingCfg -Section 'guards' -Key 'extra_disk_paths' -Fallback '[]'

# Auto-detect existing emulated-antigravity installation (never bundled or auto-installed)
$connectorInstalled = (Test-Path (Join-Path $connectorDir 'gemproxy.py'))
$healthUrl = ($GemproxyUrl.TrimEnd('/')) + '/health'
$connectorHealth = 'unreachable'
try {
    $resp = Invoke-RestMethod -Uri $healthUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
    if ($resp -and $resp.PSObject.Properties['status']) {
        $connectorHealth = [string]$resp.status
    } else {
        $connectorHealth = 'ok'
    }
} catch {
    $connectorHealth = 'unreachable'
}

$proxyPort = 48765
try {
    $uri = [Uri]$GemproxyUrl
    if ($uri.Port -gt 0) { $proxyPort = $uri.Port }
} catch {}

$Actions = New-Object System.Collections.Generic.List[object]

function Record-Action {
    param([string]$Id, [string]$Summary, [scriptblock]$Execute)
    if ($DryRun -or -not $PSCmdlet.ShouldProcess($Id, $Summary)) {
        $Actions.Add([PSCustomObject]@{ id = $Id; mode = 'dry_run'; summary = $Summary })
        return
    }
    & $Execute
    $Actions.Add([PSCustomObject]@{ id = $Id; mode = 'applied'; summary = $Summary })
}

# 1. Write config.toml
$tomlContent = @"
# Generated by always-on-t3-kit setup.ps1

[kit]
mode = $(ConvertTo-TomlEscaped $Mode)
operator_name = $(ConvertTo-TomlEscaped $OperatorName)
operator_handle = $(ConvertTo-TomlEscaped $OperatorHandle)
host_name = $(ConvertTo-TomlEscaped $HostName)
workspace_root = $(ConvertTo-TomlEscaped ($WorkspaceRoot -replace '\\', '/'))
kit_root = $(ConvertTo-TomlEscaped ($KitRoot -replace '\\', '/'))

[t3]
data_dir = $(ConvertTo-TomlEscaped $t3DataDir)
state_db = $(ConvertTo-TomlEscaped $t3StateDb)
env_id_path = $(ConvertTo-TomlEscaped $t3EnvIdPath)
server_url = $(ConvertTo-TomlEscaped $t3ServerUrl)
server_port = $t3ServerPort
runner_cmd = $(ConvertTo-TomlEscaped $t3RunnerCmd)
server_task_name = $(ConvertTo-TomlEscaped $t3ServerTaskName)
watchdog_task_name = $(ConvertTo-TomlEscaped $watchdogTaskName)
ui_retire_task_name = $(ConvertTo-TomlEscaped $uiRetireTaskName)
alert_thread_id = $(ConvertTo-TomlEscaped $alertThreadId)

[connector]
provider_name = $(ConvertTo-TomlEscaped $providerName)
gemproxy_url = $(ConvertTo-TomlEscaped $GemproxyUrl)
gemproxy_fast_url = $(ConvertTo-TomlEscaped $gemproxyFastUrl)
install_dir = $(ConvertTo-TomlEscaped ($connectorDir -replace '\\', '/'))

[notifications]
ntfy_url = $(ConvertTo-TomlEscaped $NtfyUrl)

[network]
tailscale_ip = $(ConvertTo-TomlEscaped $TailscaleIp)
magic_dns = $(ConvertTo-TomlEscaped $magicDns)

[peer]
name = $(ConvertTo-TomlEscaped $peerName)
host = $(ConvertTo-TomlEscaped $peerHost)
user = $(ConvertTo-TomlEscaped $peerUser)
ssh_key = $(ConvertTo-TomlEscaped $peerSshKey)
remote_sync_root = $(ConvertTo-TomlEscaped $peerRemoteSyncRoot)
remote_state_db = $(ConvertTo-TomlEscaped $peerRemoteStateDb)
remote_env_id_path = $(ConvertTo-TomlEscaped $peerRemoteEnvIdPath)

[browser]
enabled = $($doBrowser.ToString().ToLowerInvariant())
cdp_port = $browserCdpPort
root_dir = $(ConvertTo-TomlEscaped ($browserRootDir -replace '\\', '/'))

[visualizer]
enabled = $($doVisualizer.ToString().ToLowerInvariant())
port = $visualizerPort
task_name = $(ConvertTo-TomlEscaped $visualizerTaskName)
master_root_thread_id = $(ConvertTo-TomlEscaped $masterRootThreadId)

[guards]
protected_title_patterns = $protectedPatternsRaw
extra_disk_paths = $extraDiskPathsRaw
"@

Record-Action -Id 'write_config_toml' -Summary "Write configuration to $ConfigPath" -Execute {
    $cfgDir = Split-Path -Parent $ConfigPath
    if ($cfgDir -and -not (Test-Path $cfgDir)) {
        New-Item -Path $cfgDir -ItemType Directory -Force | Out-Null
    }
    Set-Content -Path $ConfigPath -Value $tomlContent -Encoding UTF8
}

# 2. Render templates/workspace/ placeholders into $WorkspaceRoot
$templateDir = Join-Path $KitRoot 'templates\workspace'
$placeholders = @{
    '{{OPERATOR_NAME}}'   = $OperatorName
    '{{OPERATOR_HANDLE}}' = $OperatorHandle
    '{{HOST_NAME}}'       = $HostName
    '{{WORKSPACE_ROOT}}'  = ($WorkspaceRoot -replace '\\', '/')
    '{{KIT_ROOT}}'        = ($KitRoot -replace '\\', '/')
    '{{GEMPROXY_URL}}'    = $GemproxyUrl
}

if (Test-Path $templateDir) {
    $templateFiles = Get-ChildItem -Path $templateDir -File -Recurse
    Record-Action -Id 'render_workspace_templates' -Summary "Render $($templateFiles.Count) workspace template(s) into $WorkspaceRoot" -Execute {
        if (-not (Test-Path $WorkspaceRoot)) {
            New-Item -Path $WorkspaceRoot -ItemType Directory -Force | Out-Null
        }
        foreach ($file in $templateFiles) {
            $rel = $file.FullName.Substring($templateDir.Length).TrimStart('\', '/')
            $dest = Join-Path $WorkspaceRoot $rel
            $destParent = Split-Path -Parent $dest
            if ($destParent -and -not (Test-Path $destParent)) {
                New-Item -Path $destParent -ItemType Directory -Force | Out-Null
            }
            if ((Test-Path $dest) -and -not $Force) {
                continue
            }
            $content = Get-Content -Path $file.FullName -Raw -Encoding UTF8
            foreach ($key in $placeholders.Keys) {
                $content = $content.Replace($key, $placeholders[$key])
            }
            Set-Content -Path $dest -Value $content -Encoding UTF8
        }
    }
}

# 3. Optional skills pack copy to ~/.agents/skills/
if ($doInstallSkills) {
    $skillsSrc = Join-Path $KitRoot 'skills'
    $skillsDst = Join-Path $UserHome '.agents\skills'
    if (Test-Path $skillsSrc) {
        $skillDirs = Get-ChildItem -Path $skillsSrc -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'SKILL.md') }
        Record-Action -Id 'install_skills_pack' -Summary "Copy $($skillDirs.Count) skill(s) into $skillsDst" -Execute {
            if (-not (Test-Path $skillsDst)) {
                New-Item -Path $skillsDst -ItemType Directory -Force | Out-Null
            }
            foreach ($sdir in $skillDirs) {
                $target = Join-Path $skillsDst $sdir.Name
                if ((Test-Path $target) -and -not $Force) {
                    continue
                }
                Copy-Item -Path $sdir.FullName -Destination $target -Recurse -Force
            }
        }
    }
}

# 4. Mode-specific host daemon & hardening steps
if ($Mode -eq 'always-on-server') {
    $bootstrapScript = Join-Path $KitRoot 'host\bootstrap_windows_host.ps1'
    $t3ServerScript = Join-Path $KitRoot 'host\setup_t3_server.ps1'
    $uiRetireScript = Join-Path $KitRoot 'host\t3_ui_idle_retire.py'
    $batteryGuardScript = Join-Path $KitRoot 'control_plane\scripts\battery_guard.py'

    Record-Action -Id 'bootstrap_windows_host' -Summary "Run Windows host bootstrap (clamshell power, battery guard, watchdog, firewall=$doFirewall)" -Execute {
        & $bootstrapScript -Apply -ProxyPort $proxyPort -T3Port $t3ServerPort `
            -VisualizerPort $visualizerPort -BrowserCdpPort $browserCdpPort `
            -WatchdogTaskName $watchdogTaskName -ConfigPath $ConfigPath `
            -EnableTailscaleRdpFirewall $doFirewall `
            -EnableTailscaleSshFirewall $doFirewall `
            -EnablePublicWifiHardening $doFirewall | Out-Null
    }

    Record-Action -Id 'setup_t3_server' -Summary "Register headless T3 server Scheduled Task '$t3ServerTaskName' on port $t3ServerPort for host '$HostName'" -Execute {
        & $t3ServerScript -Apply -Port $t3ServerPort -TaskName $t3ServerTaskName -EnvironmentName $HostName | Out-Null
    }

    if (Test-Path $uiRetireScript) {
        Record-Action -Id 'setup_ui_idle_retire' -Summary "Register UI idle-retire Scheduled Task '$uiRetireTaskName'" -Execute {
            $pyCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
            $pyExe = if ($pyCmd) { $pyCmd.Source } else { (Get-Command python.exe).Source }
            $argStr = "`"$uiRetireScript`" --daemon --apply --config `"$ConfigPath`""
            $action = New-ScheduledTaskAction -Execute $pyExe -Argument $argStr -WorkingDirectory $KitRoot
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
            $settings = New-ScheduledTaskSettingsSet `
                -AllowStartIfOnBatteries `
                -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit ([TimeSpan]::Zero) `
                -RestartCount 999 `
                -RestartInterval (New-TimeSpan -Minutes 1) `
                -MultipleInstances IgnoreNew `
                -Hidden
            Register-ScheduledTask -TaskName $uiRetireTaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
        }
    }

    if ($EnableBatteryGuard -and (Test-Path $batteryGuardScript)) {
        Record-Action -Id 'setup_battery_guard' -Summary "Register battery guard Scheduled Task 'AlwaysOnT3-BatteryGuard'" -Execute {
            $pyCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
            $pyExe = if ($pyCmd) { $pyCmd.Source } else { (Get-Command python.exe).Source }
            $argStr = "`"$batteryGuardScript`" --config `"$ConfigPath`" --loop-seconds 60"
            $action = New-ScheduledTaskAction -Execute $pyExe -Argument $argStr -WorkingDirectory $KitRoot
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
            $settings = New-ScheduledTaskSettingsSet `
                -AllowStartIfOnBatteries `
                -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit ([TimeSpan]::Zero) `
                -RestartCount 999 `
                -RestartInterval (New-TimeSpan -Minutes 1) `
                -MultipleInstances IgnoreNew `
                -Hidden
            Register-ScheduledTask -TaskName 'AlwaysOnT3-BatteryGuard' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
        }
    }
}

if ($doVisualizer) {
    $visInstall = Join-Path $KitRoot 'visualizer\scripts\install_scheduled_task.ps1'
    if (Test-Path $visInstall) {
        Record-Action -Id 'setup_visualizer' -Summary "Register live swarm visualizer Scheduled Task '$visualizerTaskName' on port $visualizerPort" -Execute {
            & $visInstall -Port $visualizerPort -TaskName $visualizerTaskName -ConfigPath $ConfigPath | Out-Null
        }
    }
}

$Report = [PSCustomObject]@{
    mode                 = $Mode
    dry_run              = [bool]$DryRun
    config_path          = $ConfigPath
    workspace_root       = $WorkspaceRoot
    operator_name        = $OperatorName
    operator_handle      = $OperatorHandle
    host_name            = $HostName
    gemproxy_url         = $GemproxyUrl
    t3_server_port       = $t3ServerPort
    t3_server_task_name  = $t3ServerTaskName
    visualizer_port      = $visualizerPort
    visualizer_task_name = $visualizerTaskName
    connector_dir        = $connectorDir
    connector_installed  = $connectorInstalled
    connector_health     = $connectorHealth
    install_skills       = $doInstallSkills
    enable_visualizer    = $doVisualizer
    enable_browser       = $doBrowser
    enable_battery_guard = [bool]$EnableBatteryGuard
    configure_firewall   = $doFirewall
    step_count           = $Actions.Count
    steps                = $Actions
}

if ($Json) {
    $Report | ConvertTo-Json -Depth 6
} else {
    $modeTag = if ($DryRun) { 'DRY-RUN' } else { 'APPLIED' }
    Write-Output "[setup:$modeTag] mode=$Mode host=$HostName config=$ConfigPath"
    Write-Output "  connector: installed=$connectorInstalled health=$connectorHealth ($connectorDir)"
    foreach ($item in $Actions) {
        Write-Output "  - [$($item.mode)] $($item.id): $($item.summary)"
    }
}
