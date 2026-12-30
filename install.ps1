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
if (-not ($installed | Where-Object { $_.pluginId -eq 'telegram-goals@codex-telegram-integration' })) {
    & codex plugin add telegram-goals@codex-telegram-integration
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the plugin.' }
}

if (-not $NoSetup) {
    & py -3 (Join-Path $PSScriptRoot 'plugin/telegram_goals.py') setup
    if ($LASTEXITCODE -ne 0) { throw 'Telegram pairing did not finish.' }
}

Write-Host 'Open Codex CLI, run /hooks, and trust the Telegram Goals hooks.'
Write-Host 'Restart Codex CLI so SessionStart launches the watcher.'
