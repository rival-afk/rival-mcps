# pycp installer: clones/updates pycp, installs deps, registers MCP server in OpenCode.
# Usage:  irm https://raw.githubusercontent.com/rival-afk/pycp/main/install.ps1 | iex
#         with -Local switch (download the file and run: ./install.ps1 -Local) — project instead of global.
param([switch]$Local)

$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/rival-afk/pycp.git"
$Dest = Join-Path $env:LOCALAPPDATA "pycp"
$Scope = if ($Local) { "project" } else { "global" }
Write-Host "pycp: установка ($Scope) в $Dest"

# 1) clone or update
if (Test-Path (Join-Path $Dest ".git")) {
    Write-Host "pycp: обновляю существующую установку..."
    git -C $Dest pull --ff-only
} elseif (Test-Path $Dest) {
    throw "Папка $Dest существует и не является git-репозиторием. Удалите её вручную и запустите снова."
} else {
    git clone --depth 1 $RepoUrl $Dest
}

# 2) interpreter
$py = $null
foreach ($candidate in @("python", "py", "python3")) {
    if (Get-Command $candidate -ErrorAction SilentlyContinue) { $py = $candidate; break }
}
if (-not $py) { throw "Не найден python в PATH. Установите Python 3 и запустите снова." }
Write-Host "pycp: интерпретатор: $py"

# 3) deps (fallback: venv)
& $py -m pip install -q -r (Join-Path $Dest "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host "pycp: pip install не удался, создаю venv в $Dest\.venv ..."
    & $py -m venv (Join-Path $Dest ".venv")
    $py = Join-Path $Dest ".venv\Scripts\python.exe"
    & $py -m pip install -q -r (Join-Path $Dest "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Не удалось установить зависимости в venv." }
}
$pyExe = (& $py -c "import sys; print(sys.executable)").Trim()
Write-Host "pycp: python: $pyExe"

# 4) register in OpenCode
$addArgs = @("mcp", "add", "pycp")
if (-not $Local) { $addArgs += "--global" }
$addArgs += @("--", $pyExe, (Join-Path $Dest "server.py"))

$registered = $false
$savedEap = $ErrorActionPreference
$mergeScript = Join-Path $Dest "merge_mcp_config.py"
$configDirs = if ($Local) {
    @((Get-Location).Path)
} else {
    @(
        (Join-Path $env:USERPROFILE ".config\opencode"),
        (Join-Path $env:APPDATA "opencode")
    )
}

# CLI не умеет выставлять поле protocol, а mcp>=2.3.0 говорит только на
# 2026-07-28. Поэтому после любой регистрации нормализуем запись в конфиге.
function Update-PycpConfig {
    param([string]$ConfigPath)
    if (-not (Test-Path $ConfigPath) -or -not (Test-Path $mergeScript)) { return $false }
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $py $mergeScript $ConfigPath $pyExe (Join-Path $Dest "server.py") $Dest 2>&1 | Out-String
        $code = $LASTEXITCODE
    } catch {
        $code = 1
        $output = $_.Exception.Message
    } finally {
        $ErrorActionPreference = $savedEap
    }
    if ($code -ne 0) {
        Write-Warning "pycp: не удалось обновить конфиг $ConfigPath"
        if ($output.Trim()) { Write-Warning $output.Trim() }
    }
    return ($code -eq 0)
}

if (Get-Command opencode -ErrorAction SilentlyContinue) {
    Write-Host "pycp: регистрирую MCP-сервер в OpenCode ($Scope)..."
    # stderr внешней команды не должен прерывать скрипт при ErrorActionPreference=Stop
    $ErrorActionPreference = 'Continue'
    try {
        & opencode mcp remove pycp 2>$null | Out-Null   # идемпотентность; ошибку игнорируем
        $addOutput = & opencode @addArgs 2>&1 | Out-String
        $addCode = $LASTEXITCODE
    } catch {
        $addCode = 1
        $addOutput = $_.Exception.Message
    } finally {
        $ErrorActionPreference = $savedEap
    }
    if ($addCode -eq 0) {
        $registered = $true
        $patched = $false
        foreach ($dir in $configDirs) {
            foreach ($name in @("opencode.jsonc", "opencode.json")) {
                if (Update-PycpConfig (Join-Path $dir $name)) { $patched = $true; break }
            }
            if ($patched) { break }
        }
        if (-not $patched) {
            Write-Warning "pycp: не нашёл конфиг для выставления protocol=2026-07-28; добавьте поле вручную."
        }
        Write-Host "pycp: готово. Проверка: opencode mcp list  (ожидается 'pycp  connected')"
    } else {
        Write-Warning "pycp: 'opencode mcp add' завершилось с кодом $addCode. Пробую записать конфиг напрямую..."
        if ($addOutput.Trim()) { Write-Warning $addOutput.Trim() }
    }
}

if (-not $registered) {
    # CLI может отсутствовать (например, установлено только десктопное приложение).
    # Не молчим и не печатаем "на всякий случай" JSON: дописываем найденный конфиг.
    Write-Host "pycp: ищу конфиг OpenCode, чтобы зарегистрироваться без CLI..."
    foreach ($dir in $configDirs) {
        foreach ($name in @("opencode.jsonc", "opencode.json")) {
            if (Update-PycpConfig (Join-Path $dir $name)) {
                $registered = $true
                Write-Host "pycp: готово. Перезапустите OpenCode, чтобы подключить инструменты pycp."
                break
            }
        }
        if ($registered) { break }
    }
}

if (-not $registered) {
    Write-Warning "pycp: НЕ зарегистрирован: opencode CLI и подходящий конфиг не найдены (или запись не удалась)."
    Write-Host "pycp: добавьте в opencode.json(c) вручную:"
    $snippet = @"
{
  `"mcp`": {
    `"servers`": {
      `"pycp`": {
        `"type`": `"local`",
        `"command`": [`"$($pyExe -replace '\\','/')`", `"$((Join-Path $Dest 'server.py') -replace '\\','/')`"],
        `"cwd`": `"$($Dest -replace '\\','/')`",
        `"protocol`": `"2026-07-28`"
      }
    }
  }
}
"@
    Write-Host $snippet
    throw "pycp: регистрация MCP-сервера не выполнена."
}
