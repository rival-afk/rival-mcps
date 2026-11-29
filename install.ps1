# rival-mcps: выборочная установка MCP-серверов через `irm ... | iex`.
#
#   $env:RIVAL_MCPS = "browcp,htcp"; irm https://raw.githubusercontent.com/rival-afk/rival-mcps/main/install.ps1 | iex
#   .\install.ps1 browcp htcp          # при локальном запуске можно просто аргументами
#
# Переменные: RIVAL_MCPS, RIVAL_MCPS_DIR, RIVAL_MCPS_REPO, PYTHON,
#             RIVAL_MCPS_LOCAL=1 (конфиг в текущей папке), RIVAL_MCPS_NO_REGISTER=1,
#             RIVAL_MCPS_SYSTEM=1 (без venv).

$ErrorActionPreference = 'Stop'

$repoUrl = if ($env:RIVAL_MCPS_REPO) { $env:RIVAL_MCPS_REPO } else { 'https://github.com/rival-afk/rival-mcps.git' }
$dest = if ($env:RIVAL_MCPS_DIR) { $env:RIVAL_MCPS_DIR } else { Join-Path $env:LOCALAPPDATA 'rival-mcps' }
$pyCmd = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$localConfig = @('1', 'true', 'yes') -contains ([string]$env:RIVAL_MCPS_LOCAL).ToLowerInvariant()
$noRegister = @('1', 'true', 'yes') -contains ([string]$env:RIVAL_MCPS_NO_REGISTER).ToLowerInvariant()
$useSystem = @('1', 'true', 'yes') -contains ([string]$env:RIVAL_MCPS_SYSTEM).ToLowerInvariant()

# При `irm ... | iex` аргументы не передаются — используем переменную RIVAL_MCPS.
$requested = @()
if ($args -and $args.Count -gt 0) {
    $requested = @($args)
} elseif ($env:RIVAL_MCPS) {
    $requested = @($env:RIVAL_MCPS -split '[,\s;]+' | Where-Object { $_ })
}
if ($requested.Count -eq 0) { $requested = @('all') }

$valid = @('browcp', 'htcp', 'pycp', 'all')
foreach ($name in $requested) {
    if ($valid -notcontains $name) { throw "неизвестный сервер: $name (доступны browcp, htcp, pycp, all)" }
}
$selected = @()
foreach ($name in $requested) {
    if ($name -eq 'all') { $selected = @('browcp', 'htcp', 'pycp') }
    elseif ($selected -notcontains $name) { $selected += $name }
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'git не найден — установите git и повторите' }

if (Test-Path (Join-Path $dest '.git')) {
    Write-Host "rival-mcps: обновляю $dest"
    git -C $dest pull --ff-only 2>&1 | Out-String | Write-Host
    if ($LASTEXITCODE -ne 0) { Write-Warning 'rival-mcps: не удалось обновить (локальные правки?) — оставляю как есть' }
} else {
    Write-Host "rival-mcps: клонирую $repoUrl -> $dest"
    $parent = Split-Path -Parent $dest
    if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    git clone --depth 1 $repoUrl $dest 2>&1 | Out-String | Write-Host
    if ($LASTEXITCODE -ne 0) { throw 'rival-mcps: не удалось клонировать репозиторий' }
}
$dest = (Resolve-Path $dest).Path

if ($useSystem) {
    $pyExe = $pyCmd
} else {
    $venv = Join-Path $dest '.venv'
    $winPython = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $winPython)) {
        Write-Host 'rival-mcps: создаю venv'
        & $pyCmd -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'rival-mcps: не удалось создать venv' }
    }
    $pyExe = if (Test-Path $winPython) { $winPython } else { Join-Path $venv 'bin/python' }
}

foreach ($name in $selected) {
    Write-Host "rival-mcps: ставлю зависимости $name"
    & $pyExe -m pip install --disable-pip-version-check -r (Join-Path $dest "$name\requirements.txt") 2>&1 | Out-String | Write-Host
    if ($LASTEXITCODE -ne 0) { throw "rival-mcps: не удалось установить зависимости $name" }
}

if (-not $noRegister) {
    $configDirs = if ($localConfig) {
        @((Get-Location).Path)
    } else {
        @((Join-Path $env:USERPROFILE '.config\opencode'), (Join-Path $env:APPDATA 'opencode'))
    }
    $configPath = $null
    foreach ($dir in $configDirs) {
        foreach ($file in @('opencode.jsonc', 'opencode.json')) {
            $candidate = Join-Path $dir $file
            if (Test-Path $candidate) { $configPath = $candidate; break }
        }
        if ($configPath) { break }
    }
    if (-not $configPath) {
        $configPath = Join-Path $configDirs[0] 'opencode.jsonc'
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $configPath) | Out-Null
        @'
{
  "$schema": "https://opencode.ai",
  "mcp": { "servers": {} }
}
'@ | Set-Content -Encoding utf8 -Path $configPath
    }
    $mergeScript = Join-Path $dest 'merge_mcp_config.py'
    foreach ($name in $selected) {
        & $pyExe $mergeScript add $configPath $name $pyExe (Join-Path $dest "$name\server.py") (Join-Path $dest $name) 2>&1 | Out-String | Write-Host
        if ($LASTEXITCODE -ne 0) { throw "rival-mcps: не удалось зарегистрировать $name в $configPath" }
    }
    Write-Host "rival-mcps: зарегистрировано в $configPath — перезапустите OpenCode"
}

Write-Host ("rival-mcps: готово ({0}). Папка: {1}" -f ($selected -join ', '), $dest)
