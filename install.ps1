param([switch]$NoSetup)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
    throw 'Codex CLI is required.'
}
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw 'Python 3.10 or newer is required.'
}
& py -3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }

$marketplaces = (& codex plugin marketplace list --json | ConvertFrom-Json).marketplaces
$marketplace = $marketplaces | Where-Object { $_.name -eq 'codex-telegram-integration' } | Select-Object -First 1
if (-not $marketplace) {
    & codex plugin marketplace add $PSScriptRoot
    if ($LASTEXITCODE -ne 0) { throw 'Could not add the plugin marketplace.' }
} elseif ([IO.Path]::GetFullPath($marketplace.root) -ne [IO.Path]::GetFullPath($PSScriptRoot)) {
    throw "Marketplace already points to $($marketplace.root). Remove it before installing from this folder."
}

$installed = (& codex plugin list --json | ConvertFrom-Json).installed
$installedPlugin = $installed | Where-Object { $_.pluginId -eq 'telegram-goals@codex-telegram-integration' } | Select-Object -First 1
$sourceVersion = (Get-Content -Raw (Join-Path $PSScriptRoot 'plugin/plugin.json') | ConvertFrom-Json).version
if ($installedPlugin -and $installedPlugin.version -ne $sourceVersion) {
    & codex plugin remove telegram-goals@codex-telegram-integration
    if ($LASTEXITCODE -ne 0) { throw 'Could not remove the old plugin version.' }
    $installedPlugin = $null
}
if (-not $installedPlugin) {
    & codex plugin add telegram-goals@codex-telegram-integration
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the plugin.' }
}

if (-not $NoSetup) {
    & py -3 (Join-Path $PSScriptRoot 'plugin/telegram_goals.py') setup
    if ($LASTEXITCODE -ne 0) { throw 'Telegram pairing did not finish.' }
}

& py -3 (Join-Path $PSScriptRoot 'scripts/manage_hooks.py') install
if ($LASTEXITCODE -ne 0) { throw 'Could not register the Codex hooks.' }

Write-Host 'At your shell prompt, run codex to open a new Codex CLI session.'
Write-Host 'At the interactive Codex prompt, type /hooks and trust the Telegram Goals hooks.'
Write-Host 'Then exit and run codex again so SessionStart launches the watcher.'
