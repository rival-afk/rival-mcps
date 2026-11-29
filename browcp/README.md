# browcp

MCP-сервер для управления **обычным браузером** через Chrome DevTools Protocol.
Playwright используется как библиотека автоматизации, но браузер — настоящий Chrome,
Chromium или Edge (уже установленный в системе), а не «internal browser» Playwright.

## Подключение

Есть два варианта:

1. **Подключиться к уже открытому браузеру:**

   ```powershell
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir=C:\temp\chrome-debug
   ```

   Затем вызвать инструмент `browser_connect` с `cdp_url = "http://127.0.0.1:9222"`.
   Современный Chrome требует нестандартный `--user-data-dir` для remote debugging —
   уже открытый браузер с обычным профилем подключить не получится.

2. **Пусть browcp запустит браузер сам:**

   `browser_launch(headless=false, cdp_port=9222)` — найдёт Chrome/Edge, создаст отдельный
   профиль `.profile/` рядом с `server.py`, запустит браузер с `--remote-debugging-port`
   и подключится. Первый вызов любого инструмента страницы делает это автоматически.

## Инструменты

| Инструмент | Назначение |
|---|---|
| `browser_status`, `browser_launch`, `browser_connect`, `browser_close` | подключение/запуск/отключение |
| `browser_tabs`, `browser_new_tab`, `browser_select_tab`, `browser_close_tab` | вкладки (нумеруются с 0) |
| `browser_navigate`, `browser_history` | навигация, назад/вперёд/reload |
| `browser_screenshot` | PNG на диск, возвращает путь (не base64) |
| `browser_dom`, `browser_query`, `browser_evaluate` | чтение DOM (text/html/outer/value), поиск по CSS, произвольный JS |
| `browser_click`, `browser_fill`, `browser_press`, `browser_select`, `browser_hover` | действия с элементами |
| `browser_wait`, `browser_scroll` | ожидание и прокрутка |
| `browser_cookies`, `browser_set_cookies` | cookie браузера (можно передать в `htcp`) |
| `browser_network` | последние запросы/ответы страницы (метод, URL, статус) |

Пример потока: `browser_launch` → `browser_navigate(url)` → `browser_dom("main", mode="text")`
→ `browser_click(selector: "button#submit")` → `browser_wait(".result")` →
`browser_screenshot()`.

## Переменные окружения

| Переменная | По умолчанию | Что задаёт |
|---|---|---|
| `BROWSECP_EXECUTABLE` | авто-поиск | путь к `chrome.exe` / `msedge.exe` / `chromium` |
| `BROWSECP_CDP_URL` | `http://127.0.0.1:9222` | endpoint для `browser_connect` |
| `BROWSECP_CDP_PORT` | `9222` | порт при запуске браузера |
| `BROWSECP_HEADLESS` | `0` | `1` — запускать без окна |
| `BROWSECP_PROFILE_DIR` | `./.profile` | профиль запущенного браузера |
| `BROWSECP_SCREENSHOTS_DIR` | `./screenshots` | куда сохранять скриншоты |
| `BROWSECP_MAX_CHARS` | `20000` | лимит вывода инструментов |
| `BROWSECP_LAUNCH_TIMEOUT` | `25` | сколько ждать CDP при запуске (сек) |

## Установка

```powershell
python -m pip install -r requirements.txt
```

Браузер скачивать не нужно: `playwright` только управляет установленным Chrome/Edge.
Если браузер не найден автоматически, задайте `BROWSECP_EXECUTABLE`.
