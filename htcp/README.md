# htcp

MCP-сервер — HTTP-клиент с произвольными заголовками и телом запроса.
В отличие от `webfetch`, здесь доступны любые методы и заголовки, POST/PUT/PATCH/DELETE,
JSON, form и сырое тело, cookie между вызовами и сохранение сессии на диск.

## Инструменты

| Инструмент | Назначение |
|---|---|
| `http_request` | произвольный метод: `headers`, `params`, `body` / `json_body` / `form`, `cookies`, `auth`, `verify_ssl`, `save_path` |
| `http_get`, `http_post` | короткие формы для GET и POST |
| `http_download` | записать бинарный ответ в файл |
| `http_set_headers`, `http_default_headers` | заголовки для всех запросов (например `Authorization`) |
| `http_set_cookies`, `http_get_cookies`, `http_clear_cookies` | cookie сессии |
| `http_save_state`, `http_load_state` | сохранить/загрузить заголовки + cookie в JSON |
| `http_info` | текущая конфигурация клиента |

Ответ содержит статус, финальный URL, время запроса, все заголовки (включая повторяющиеся
`Set-Cookie`), установленные cookie, историю редиректов и тело. JSON-ответ форматируется
красиво; текстовое тело обрезается по `max_response_chars`.

## Примеры

Просто GET:

```
http_get(url="https://api.example.com/items", headers={"Accept": "application/json"})
```

POST с JSON и авторизацией:

```
http_set_headers({"Authorization": "Bearer <token>", "Accept": "application/json"})
http_post(url="https://api.example.com/login", json_body={"login": "user", "password": "pass"})
http_post(url="https://api.example.com/data", json_body={"id": 42}, headers={"X-Trace": "abc"})
```

Форма (как у многих сайтов) и сырое тело:

```
http_post(url="https://e-aversev.by/...", form={"login": "x", "password": "y"})
http_request(method="PUT", url="...", body="<xml>...</xml>", headers={"Content-Type": "application/xml"})
```

Сессия с cookie между вызовами сохраняется автоматически; чтобы пережить перезапуск агента:

```
http_save_state()          # session.json рядом с server.py
http_load_state()          # восстановить заголовки и cookie
```

Адрес без схемы автоматически дополняется `https://`.

## Переменные окружения

| Переменная | По умолчанию | Что задаёт |
|---|---|---|
| `HTTPCP_DEFAULT_TIMEOUT` | `30` | таймаут запросов, сек |
| `HTTPCP_MAX_CHARS` | `20000` | лимит вывода тела ответа |
| `HTTPCP_STATE_PATH` | `./session.json` | файл сессии по умолчанию |

## Установка

```powershell
python -m pip install -r requirements.txt
```
