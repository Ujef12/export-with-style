# Install Export with Style into QGIS default profile
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pluginSrc = Join-Path $scriptDir "export_with_style"
$qgisPluginsDir = Join-Path $env:APPDATA "QGIS\QGIS3\profiles\default\python\plugins"
$pluginDest = Join-Path $qgisPluginsDir "export_with_style"
$legacyDest = Join-Path $qgisPluginsDir "styled_export_plus"

if (-not (Test-Path $qgisPluginsDir)) {
    New-Item -ItemType Directory -Path $qgisPluginsDir -Force | Out-Null
}

if (Test-Path $legacyDest) {
    Remove-Item -Path $legacyDest -Recurse -Force
    Write-Host "Removed previous plugin version: $legacyDest"
}

if (Test-Path $pluginDest) {
    Remove-Item -Path $pluginDest -Recurse -Force
}

Copy-Item -Path $pluginSrc -Destination $pluginDest -Recurse -Force
Write-Host "Installed Export with Style to: $pluginDest"
Write-Host "Restart QGIS and enable 'Export with Style' in Plugins -> Manage and Install Plugins."
