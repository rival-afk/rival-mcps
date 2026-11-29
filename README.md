# rival-mcps

Три MCP-сервера для агентов (OpenCode, Claude Code и др.), работающих по stdio:

|_server_|_что делает_|_зависимости_|
|---|---|---|
| [`browcp`](browcp/) | Управляет **обычным браузером** (Chrome / Chromium / Edge) через CDP: вкладки, клики, ввод, DOM, JavaScript, скриншоты, cookie, сетевой лог | `mcp`, `playwright` |
| [`htcp`](htcp/) | Полноценный **HTTP-клиент**: любые методы и заголовки, POST с JSON / form / сырым телом, cookie и сессии, сохранение ответов в файл | `mcp`, `httpx` |
| [`pycp`](pycp/) | Запускает временные Python-скрипты и inline-код; управляемые скрипты автоудаляются через 5 минут | `mcp` |

Зачем:
- **browcp** — вместо «дёрнуть Edge через `--headless --screenshot` и гадать по HTML»: живая страница, клики, чтение DOM, выполнение JS и скриншоты в реальном браузере.
- **htcp** — вместо `webfetch` (в основном GET): произвольные `headers`, `POST`, JSON, cookie — удобно для разбора API.
- **pycp** — запуск кода от имени пользователя без песочницы, флаги/аргументы/stdin, таймер удаления скриптов.

## Быстрый старт

### Автоустановка одной командой (выборочно)

Скрипты сами клонируют репозиторий, создают venv, ставят зависимости **только выбранных**
серверов и прописывают их в конфиг OpenCode (с правильным `protocol`). Если серверы не
указаны — ставятся все три.

**Linux / macOS (curl | sh):**

```sh
curl -fsSL https://raw.githubusercontent.com/rival-afk/rival-mcps/main/install.sh | sh -s -- browcp htcp
```

**Windows PowerShell (irm | iex):**

```powershell
$env:RIVAL_MCPS = "browcp,htcp"; irm https://raw.githubusercontent.com/rival-afk/rival-mcps/main/install.ps1 | iex
```

Вместо `irm` можно использовать `iwr -useb ... | iex`. Доступные имена: `browcp`, `htcp`,
`pycp`, `all`. При локальном запуске скрипта можно передать аргументы напрямую:
`.\install.ps1 browcp htcp` / `sh install.sh htcp`.

Полезные переменные окружения:

| Переменная | Что задаёт |
|---|---|
| `RIVAL_MCPS` | список серверов для установки (`browcp,htcp`), по умолчанию `all` |
| `RIVAL_MCPS_DIR` | куда клонировать репозиторий (по умолчанию `~/.local/share/rival-mcps` / `%LOCALAPPDATA%\rival-mcps`) |
| `RIVAL_MCPS_LOCAL` | `1` — записать конфиг в текущую папку вместо глобального `~/.config/opencode` |
| `RIVAL_MCPS_NO_REGISTER` | `1` — только скачать/установить, не трогать конфиг OpenCode |
| `RIVAL_MCPS_SYSTEM` | `1` — не создавать venv, ставить зависимости в текущий Python |
| `PYTHON` | интерпретатор для venv |

`install.sh` также понимает флаги `--dir PATH`, `--python PATH`, `--local`, `--system`,
`--no-register` (например `sh -s -- htcp --local`). После установки перезапустите OpenCode.

### Установка вручную

```powershell
python -m pip install -r browcp/requirements.txt -r htcp/requirements.txt -r pycp/requirements.txt
```

`browcp` использует установленный Chrome/Chromium/Edge — отдельно скачивать браузер через
`playwright install` не нужно. Если браузер лежит в нестандартном месте, задайте
`BROWSECP_EXECUTABLE`.

### Регистрация в OpenCode

`~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "$schema": "https://opencode.ai",
  "mcp": {
    "timeout": { "startup": 30000, "catalog": 15000, "execution": 60000 },
    "servers": {
      "browcp": {
        "type": "local",
        "command": ["python", "F:/projects/rival-mcps/browcp/server.py"],
        "cwd": "F:/projects/rival-mcps/browcp",
        "protocol": "2026-07-28"
      },
      "htcp": {
        "type": "local",
        "command": ["python", "F:/projects/rival-mcps/htcp/server.py"],
        "cwd": "F:/projects/rival-mcps/htcp",
        "protocol": "2026-07-28"
      },
      "pycp": {
        "type": "local",
        "command": ["python", "F:/projects/rival-mcps/pycp/server.py"],
        "cwd": "F:/projects/rival-mcps/pycp",
        "protocol": "2026-07-28"
      }
    }
  }
}
```

> **Важно.** `mcp>=2.3.0` говорит только на ревизии MCP `2026-07-28`; без поля
> `"protocol": "2026-07-28"` OpenCode 2.x шлёт legacy `initialize` и подключение падает.
> После изменения конфига перезапустите OpenCode.

## Тесты

```powershell
python -m unittest discover -s tests -v
```

Тесты `htcp` поднимают локальный HTTP-сервер; тесты `browcp` запускают установленный
браузер в headless-режиме (пропускаются, если браузер не найден). Сеть не требуется.

## История

`pycp` перенесён в этот репозиторий вместе с историей коммитов (`git subtree`) из
`rival-afk/pycp`. Telegram-MCP (`tg-mcp`) удалён полностью: репозиторий, локальные файлы
и запись в конфиге OpenCode.
