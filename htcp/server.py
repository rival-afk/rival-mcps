"""htcp — MCP-сервер: полноценный HTTP-клиент для агентов.

В отличие от webfetch, умеет любые методы и заголовки, POST с JSON/form/сырым телом,
сохраняет cookie между вызовами, показывает заголовки и тело ответа, умеет писать
бинарные ответы на диск и сохранять/загружать сессию (cookie + заголовки) в JSON.

Переменные окружения:
    HTTPCP_DEFAULT_TIMEOUT  таймаут по умолчанию, сек (30)
    HTTPCP_MAX_CHARS        лимит вывода тела ответа (20000)
    HTTPCP_STATE_PATH       файл сессии по умолчанию (session.json рядом с server.py)

Запуск: python server.py  (транспорт stdio).
"""

from __future__ import annotations

import json
import os
from http.cookiejar import domain_match
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from mcp.server.mcpserver import MCPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TIMEOUT = float(os.environ.get("HTTPCP_DEFAULT_TIMEOUT", "30"))
MAX_CHARS = int(os.environ.get("HTTPCP_MAX_CHARS", "20000"))
STATE_PATH = os.path.abspath(
    os.path.expandvars(os.path.expanduser(os.environ.get("HTTPCP_STATE_PATH", os.path.join(BASE_DIR, "session.json"))))
)


class ToolError(Exception):
    """Ошибка, которую нужно вернуть агенту как обычный ответ инструмента."""


def fmt(value: Any, max_chars: int = MAX_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str)
    if len(text) > max_chars:
        return text[:max_chars] + f"\n… [обрезано {len(text) - max_chars} симв.]"
    return text


class HTTPState:
    def __init__(self) -> None:
        self.verify_ssl = True
        self.client = httpx.AsyncClient(follow_redirects=True, timeout=DEFAULT_TIMEOUT, verify=self.verify_ssl)
        self.default_headers: dict[str, str] = {}

    async def set_verify_ssl(self, verify_ssl: bool) -> None:
        """httpx задаёт verify только при создании клиента — пересоздаём его, сохраняя cookie."""
        if verify_ssl == self.verify_ssl:
            return
        old = self.client
        client = httpx.AsyncClient(follow_redirects=True, timeout=DEFAULT_TIMEOUT, verify=verify_ssl)
        for cookie in old.cookies.jar:
            client.cookies.set(cookie.name, cookie.value, domain=cookie.domain, path=cookie.path)
        self.client = client
        self.verify_ssl = verify_ssl
        await old.aclose()

    def normalize_url(self, url: str) -> str:
        url = (url or "").strip()
        if not url:
            raise ToolError("не задан url")
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        return url

    def cookies(self, url: str = "") -> list[dict]:
        result: list[dict] = []
        host = urlparse(url).hostname if url else ""
        for cookie in self.client.cookies.jar:
            if host:
                cookie_domain = (cookie.domain or "").lstrip(".")
                if not domain_match(cookie_domain, host):
                    continue
                path = (cookie.path or "/").split("?")[0] or "/"
                if not urlparse(url).path.startswith(path.rstrip("/")):
                    continue
            result.append(
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path,
                    "expires": cookie.expires,
                }
            )
        return result


STATE = HTTPState()


def safe(message: str) -> str:
    return "ошибка: " + message


mcp = MCPServer(
    "htcp",
    instructions=(
        "Полноценный HTTP-клиент: любые методы и заголовки, POST с JSON/form/сырым телом, "
        "cookie сохраняются между вызовами. Заголовки по умолчанию задаются через http_set_headers "
        "(например Authorization), сессию можно сохранить и загрузить через http_save_state/http_load_state. "
        "Ответ возвращает статус, заголовки, cookie, тело и историю редиректов."
    ),
)


def format_response(response: httpx.Response, max_chars: int, save_path: str) -> str:
    headers = [[key, value] for key, value in response.headers.multi_items()]
    cookies = [
        {"name": cookie.name, "value": cookie.value, "domain": cookie.domain, "path": cookie.path}
        for cookie in response.cookies.jar
    ]
    result: dict[str, Any] = {
        "status": f"{response.status_code} {response.reason_phrase}",
        "url": str(response.url),
        "elapsed_ms": round(response.elapsed.total_seconds() * 1000, 1),
        "headers": headers,
        "cookies_set": cookies,
    }
    if response.history:
        result["redirects"] = [
            {"status": item.status_code, "url": str(item.url), "location": item.headers.get("location")}
            for item in response.history
        ]

    if save_path.strip():
        path = os.path.abspath(os.path.expandvars(os.path.expanduser(save_path)))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(response.content)
        result["saved_to"] = path
        result["bytes"] = len(response.content)
    else:
        content_type = response.headers.get("content-type", "")
        if "json" in content_type.lower():
            try:
                result["body"] = json.dumps(response.json(), ensure_ascii=False, indent=2)
            except (ValueError, json.JSONDecodeError):
                result["body"] = response.text
        else:
            result["body"] = response.text
        result["bytes"] = len(response.content)
        result["content_type"] = content_type
    return fmt(result, max_chars)


async def do_request(
    method: str,
    url: str,
    headers: Optional[dict],
    params: Optional[dict],
    body: str,
    json_body: Any,
    form: Optional[dict],
    cookies: Optional[dict],
    auth: Optional[list[str]],
    timeout_seconds: float,
    follow_redirects: bool,
    verify_ssl: bool,
    max_response_chars: int,
    save_path: str,
) -> str:
    target = STATE.normalize_url(url)
    supplied = sum([bool(body), json_body is not None, form is not None])
    if supplied > 1:
        raise ToolError("одновременно можно передать только одно из: body, json_body, form")
    await STATE.set_verify_ssl(verify_ssl)
    request_headers = {**STATE.default_headers, **{str(k): str(v) for k, v in (headers or {}).items()}}
    kwargs: dict[str, Any] = {
        "headers": request_headers,
        "params": params,
        "timeout": max(timeout_seconds, 0.1),
        "follow_redirects": follow_redirects,
    }
    if cookies:
        kwargs["cookies"] = {str(k): str(v) for k, v in cookies.items()}
    if auth:
        if len(auth) != 2:
            raise ToolError("auth должен быть списком из двух элементов: [логин, пароль]")
        kwargs["auth"] = httpx.BasicAuth(auth[0], auth[1])
    if body:
        kwargs["content"] = body.encode("utf-8")
    elif json_body is not None:
        kwargs["json"] = json_body
    elif form is not None:
        kwargs["data"] = form
    try:
        response = await STATE.client.request(method.upper(), target, **kwargs)
    except httpx.HTTPError as exc:
        raise ToolError(f"HTTP-запрос не удался: {type(exc).__name__}: {exc}") from exc
    result = format_response(response, max_response_chars, save_path)
    return result


# ---------- запросы ----------


@mcp.tool()
async def http_request(
    method: str = "GET",
    url: str = "",
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    body: str = "",
    json_body: Any = None,
    form: Optional[dict] = None,
    cookies: Optional[dict] = None,
    auth: Optional[list[str]] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT,
    follow_redirects: bool = True,
    verify_ssl: bool = True,
    max_response_chars: int = MAX_CHARS,
    save_path: str = "",
) -> str:
    """Отправляет HTTP-запрос с произвольными заголовками/телом и возвращает статус, заголовки и ответ.

    Args:
        method: GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS — любой метод.
        url: адрес; без схемы автоматически добавляется https://.
        headers: заголовки запроса (объединяются с заголовками по умолчанию).
        params: параметры строки запроса (query string).
        body: сырое тело запроса как строка (несовместимо с json_body/form).
        json_body: тело запроса как JSON-объект/список (несовместимо с body/form).
        form: тело запроса как form-данные (несовместимо с body/json_body).
        cookies: cookie только для этого запроса (объединяются с сессионными).
        auth: [логин, пароль] для HTTP Basic Auth.
        timeout_seconds: таймаут в секундах.
        follow_redirects: следовать редиректам (по умолчанию да).
        verify_ssl: проверять TLS-сертификат (по умолчанию да).
        max_response_chars: лимит вывода тела ответа.
        save_path: сохранить тело ответа в файл (для бинарников) вместо вывода в текст.
    """
    try:
        return await do_request(
            method, url, headers, params, body, json_body, form, cookies, auth,
            timeout_seconds, follow_redirects, verify_ssl, max_response_chars, save_path,
        )
    except ToolError as exc:
        return safe(str(exc))
    except (OSError, ValueError) as exc:
        return safe(str(exc))


@mcp.tool()
async def http_get(
    url: str,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT,
    max_response_chars: int = MAX_CHARS,
) -> str:
    """GET-запрос (короткая форма http_request).

    Args:
        url: адрес.
        headers: дополнительные заголовки.
        params: параметры строки запроса.
        timeout_seconds: таймаут в секундах.
        max_response_chars: лимит вывода тела.
    """
    try:
        return await do_request("GET", url, headers, params, "", None, None, None, None,
                                timeout_seconds, True, True, max_response_chars, "")
    except (ToolError, OSError, ValueError) as exc:
        return safe(str(exc))


@mcp.tool()
async def http_post(
    url: str,
    headers: Optional[dict] = None,
    json_body: Any = None,
    body: str = "",
    form: Optional[dict] = None,
    params: Optional[dict] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT,
    max_response_chars: int = MAX_CHARS,
) -> str:
    """POST-запрос (короткая форма http_request) — JSON, сырое тело или form.

    Args:
        url: адрес.
        headers: дополнительные заголовки.
        json_body: JSON-объект для отправки.
        body: сырое тело строкой.
        form: form-данные.
        params: параметры строки запроса.
        timeout_seconds: таймаут в секундах.
        max_response_chars: лимит вывода тела.
    """
    try:
        return await do_request("POST", url, headers, params, body, json_body, form, None, None,
                                timeout_seconds, True, True, max_response_chars, "")
    except (ToolError, OSError, ValueError) as exc:
        return safe(str(exc))


@mcp.tool()
async def http_download(url: str, path: str, headers: Optional[dict] = None, timeout_seconds: float = 60) -> str:
    """Скачивает ответ в файл (бинарники, PDF, архивы).

    Args:
        url: адрес.
        path: путь к файлу назначения.
        headers: дополнительные заголовки.
        timeout_seconds: таймаут в секундах.
    """
    try:
        return await do_request("GET", url, headers, None, "", None, None, None, None,
                                timeout_seconds, True, True, MAX_CHARS, path)
    except (ToolError, OSError, ValueError) as exc:
        return safe(str(exc))


# ---------- заголовки и cookie ----------


@mcp.tool()
def http_set_headers(headers: dict, merge: bool = True) -> str:
    """Задаёт заголовки по умолчанию для всех последующих запросов (например Authorization).

    Args:
        headers: словарь заголовков.
        merge: True — объединить с текущими, False — заменить все.
    """
    values = {str(k): str(v) for k, v in (headers or {}).items()}
    if not merge:
        STATE.default_headers.clear()
    STATE.default_headers.update(values)
    return f"заголовки по умолчанию ({len(STATE.default_headers)}):\n{fmt(STATE.default_headers)}"


@mcp.tool()
def http_default_headers() -> str:
    """Показывает текущие заголовки по умолчанию."""
    return fmt(STATE.default_headers or {})


@mcp.tool()
def http_set_cookies(cookies: dict, domain: str = "", path: str = "/") -> str:
    """Добавляет cookie в сессию (сохраняются между запросами).

    Args:
        cookies: словарь имя -> значение (либо словари name/value/domain/path).
        domain: домен для всех cookie (необязательно; можно задать внутри каждого словаря).
        path: путь cookie (по умолчанию /).
    """
    try:
        count = 0
        for name, value in (cookies or {}).items():
            if isinstance(value, dict):
                STATE.client.cookies.set(
                    name,
                    str(value.get("value", "")),
                    domain=value.get("domain") or domain or None,
                    path=value.get("path") or path,
                )
            else:
                STATE.client.cookies.set(str(name), str(value), domain=domain or None, path=path)
            count += 1
        return f"добавлено cookie в сессию: {count}"
    except (ValueError, TypeError) as exc:
        return safe(str(exc))


@mcp.tool()
def http_get_cookies(url: str = "") -> str:
    """Показывает cookie сессии; при указании url — только подходящие для него.

    Args:
        url: URL для фильтрации cookie по домену и пути.
    """
    return fmt(STATE.cookies(url))


@mcp.tool()
def http_clear_cookies() -> str:
    """Очищает все cookie сессии."""
    STATE.client.cookies.clear()
    return "cookie сессии очищены"


@mcp.tool()
def http_save_state(path: str = "") -> str:
    """Сохраняет сессию (заголовки + cookie) в JSON-файл.

    Args:
        path: путь к файлу; по умолчанию session.json рядом с server.py.
    """
    target = os.path.abspath(os.path.expandvars(os.path.expanduser(path or STATE_PATH)))
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    state = {
        "default_headers": STATE.default_headers,
        "cookies": [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in STATE.client.cookies.jar
        ],
    }
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
    return f"сессия сохранена: {target}"


@mcp.tool()
def http_load_state(path: str = "") -> str:
    """Загружает сессию (заголовки + cookie) из JSON-файла.

    Args:
        path: путь к файлу; по умолчанию session.json рядом с server.py.
    """
    target = os.path.abspath(os.path.expandvars(os.path.expanduser(path or STATE_PATH)))
    try:
        with open(target, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError) as exc:
        return safe(f"не удалось прочитать сессию {target}: {exc}")
    STATE.default_headers = {str(k): str(v) for k, v in (state.get("default_headers") or {}).items()}
    STATE.client.cookies.clear()
    for item in state.get("cookies") or []:
        if isinstance(item, dict) and item.get("name"):
            STATE.client.cookies.set(
                str(item["name"]),
                str(item.get("value", "")),
                domain=item.get("domain") or None,
                path=item.get("path") or "/",
            )
    return (
        f"сессия загружена: {target}\n"
        f"заголовков: {len(STATE.default_headers)}, cookie: {len(list(STATE.client.cookies.jar))}"
    )


@mcp.tool()
def http_info() -> str:
    """Показывает текущую конфигурацию клиента: таймаут, заголовки и число cookie."""
    return fmt(
        {
            "default_timeout": STATE.client.timeout.read,
            "default_headers": STATE.default_headers,
            "cookies": len(list(STATE.client.cookies.jar)),
            "state_path": STATE_PATH,
            "max_response_chars": MAX_CHARS,
        }
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
