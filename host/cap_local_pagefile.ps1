<#
.SYNOPSIS
Caps runaway Windows AutomaticManagedPagefile on C:\pagefile.sys (defaults to 16 GB initial / 32 GB max).
Defaults to non-destructive -DryRun mode unless -Apply is explicitly passed.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Apply,
    [bool]$DryRun = (-not $Apply),
    [Alias('Drive')]
    [ValidatePattern('^[A-Za-z]:?$')]
    [string]$DriveLetter = 'C',
    [int]$InitialSizeMB = 16384,
    [int]$MaximumSizeMB = 32768,
    [switch]$NoElevate,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($WhatIfPreference) { $DryRun = $true }

if ($InitialSizeMB -lt 1024 -or $MaximumSizeMB -lt $InitialSizeMB) {
    throw 'InitialSizeMB must be >= 1024 and MaximumSizeMB must be >= InitialSizeMB.'
}

$drive = $DriveLetter.Trim().TrimEnd(':').ToUpperInvariant()
$pagefileSpec = "${drive}:\pagefile.sys $InitialSizeMB $MaximumSizeMB"
$mmPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management'

if ($DryRun -or -not $PSCmdlet.ShouldProcess($mmPath, "Set PagingFiles = '$pagefileSpec'")) {
    $report = [PSCustomObject]@{
        dry_run         = $true
        registry_path   = $mmPath
        paging_files    = $pagefileSpec
        initial_size_mb = $InitialSizeMB
        maximum_size_mb = $MaximumSizeMB
    }
    if ($Json) { $report | ConvertTo-Json -Depth 4 } else { Write-Output "[cap_local_pagefile:DRY-RUN] Would set PagingFiles = '$pagefileSpec'" }
    exit 0
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    if ($NoElevate) {
        throw 'Administrator privileges are required to modify HKLM Memory Management PagingFiles.'
    }
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply -DriveLetter $drive -InitialSizeMB $InitialSizeMB -MaximumSizeMB $MaximumSizeMB -NoElevate"
    $proc = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $argList -Wait -PassThru
    exit $proc.ExitCode
}

$cs = Get-CimInstance -ClassName Win32_ComputerSystem
if ($cs.AutomaticManagedPagefile) {
    Set-CimInstance -InputObject $cs -Property @{ AutomaticManagedPagefile = $false }
}
Set-ItemProperty -Path $mmPath -Name 'PagingFiles' -Type MultiString -Value @($pagefileSpec)
$report = [PSCustomObject]@{
    dry_run         = $false
    registry_path   = $mmPath
    paging_files    = $pagefileSpec
    initial_size_mb = $InitialSizeMB
    maximum_size_mb = $MaximumSizeMB
}
if ($Json) {
    $report | ConvertTo-Json -Depth 4
} else {
    Write-Output "[cap_local_pagefile:APPLIED] Set PagingFiles = '$pagefileSpec'. Reboot once to apply the cap ($([math]::Round($InitialSizeMB / 1024, 1)) GB initial)."
}
