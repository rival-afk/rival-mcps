"""browcp — MCP-сервер, управляющий обычным браузером (Chrome / Chromium / Edge) через CDP.

Браузер не «симулируется»: можно подключиться к уже запущенному браузеру с
--remote-debugging-port=9222 (browser_connect) или запустить обычный Chrome/Edge
с отдельным профилем (browser_launch). Дальше — вкладки, клики, ввод, скриншоты,
DOM, JS и сетевой лог.

Переменные окружения:
    BROWSECP_EXECUTABLE     путь к chrome.exe / msedge.exe / chromium
    BROWSECP_CDP_URL        endpoint CDP по умолчанию (http://127.0.0.1:9222)
    BROWSECP_CDP_PORT       порт при запуске браузера (9222)
    BROWSECP_HEADLESS       1 — запускать без окна
    BROWSECP_PROFILE_DIR    профиль для запущенного браузера
    BROWSECP_SCREENSHOTS_DIR папка скриншотов
    BROWSECP_MAX_CHARS      лимит вывода инструментов

Запуск: python server.py  (транспорт stdio).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXECUTABLE = os.environ.get("BROWSECP_EXECUTABLE", "")
DEFAULT_ENDPOINT = os.environ.get("BROWSECP_CDP_URL", "http://127.0.0.1:9222")
DEFAULT_PORT = int(os.environ.get("BROWSECP_CDP_PORT", "9222"))
DEFAULT_HEADLESS = os.environ.get("BROWSECP_HEADLESS", "0").lower() in ("1", "true", "yes")
PROFILE_DIR = os.path.abspath(
    os.path.expandvars(os.path.expanduser(os.environ.get("BROWSECP_PROFILE_DIR", os.path.join(BASE_DIR, ".profile"))))
)
SCREENSHOTS_DIR = os.path.abspath(
    os.path.expandvars(
        os.path.expanduser(os.environ.get("BROWSECP_SCREENSHOTS_DIR", os.path.join(BASE_DIR, "screenshots")))
    )
)
MAX_CHARS = int(os.environ.get("BROWSECP_MAX_CHARS", "20000"))
LAUNCH_TIMEOUT = int(os.environ.get("BROWSECP_LAUNCH_TIMEOUT", "25"))


class ToolError(Exception):
    """Ошибка, которую нужно показать агенту как обычный ответ инструмента."""


def fmt(value: Any, max_chars: int = MAX_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str)
    if len(text) > max_chars:
        return text[:max_chars] + f"\n… [обрезано {len(text) - max_chars} симв.]"
    return text


def find_browser() -> str:
    candidates: list[str] = [EXECUTABLE]
    if os.name == "nt":
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(key, "")
            if base:
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    for name in ("google-chrome", "chrome", "chromium", "chromium-browser", "msedge"):
        candidates.append(shutil.which(name) or "")
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def endpoint_version(endpoint: str, timeout: float = 1.0) -> Optional[dict]:
    url = endpoint.rstrip("/") + "/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        return None


async def endpoint_alive(endpoint: str, timeout: float = 1.0) -> bool:
    return await asyncio.to_thread(endpoint_version, endpoint, timeout) is not None


class BrowserState:
    def __init__(self) -> None:
        self.pw: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.process: Optional[subprocess.Popen] = None
        self.endpoint = DEFAULT_ENDPOINT
        self.executable = ""
        self.headless = DEFAULT_HEADLESS
        self.owned = False
        self.current = 0
        self.network: deque[dict] = deque(maxlen=300)

    # ---------- подключение ----------

    async def ensure(self) -> None:
        if self.browser is not None and self.context is not None:
            try:
                if self.browser.is_connected():
                    return
            except PlaywrightError:
                pass
            self.browser = None
            self.context = None
        if self.pw is None:
            self.pw = await async_playwright().start()
        if await endpoint_alive(self.endpoint):
            await self._connect(self.endpoint, owned=False)
            return
        await self.launch()

    async def _connect(self, endpoint: str, owned: bool, process: Optional[subprocess.Popen] = None) -> None:
        browser = await self.pw.chromium.connect_over_cdp(endpoint)
        contexts = browser.contexts
        context = contexts[0] if contexts else await browser.new_context()
        for page in context.pages:
            self._listen(page)
        context.on("page", lambda page: self._listen(page))
        self.browser = browser
        self.context = context
        self.endpoint = endpoint
        self.owned = owned
        self.process = process
        self.current = 0

    def _listen(self, page: Any) -> None:
        def on_request(request: Any) -> None:
            self.network.append(
                {
                    "kind": "request",
                    "method": request.method,
                    "url": request.url,
                    "status": None,
                    "time": round(time.time(), 3),
                }
            )

        def on_response(response: Any) -> None:
            for item in reversed(self.network):
                if item["kind"] == "request" and item["url"] == response.url and item["status"] is None:
                    item["status"] = response.status
                    break
            else:
                self.network.append(
                    {
                        "kind": "response",
                        "method": "",
                        "url": response.url,
                        "status": response.status,
                        "time": round(time.time(), 3),
                    }
                )

        page.on("request", on_request)
        page.on("response", on_response)

    async def launch(
        self,
        headless: Optional[bool] = None,
        cdp_port: Optional[int] = None,
        executable_path: str = "",
        url: str = "",
    ) -> str:
        if self.browser is not None and self.context is not None:
            try:
                if self.browser.is_connected():
                    return f"браузер уже подключён: {self.endpoint}"
            except PlaywrightError:
                pass
        port = cdp_port if cdp_port is not None else DEFAULT_PORT
        endpoint = f"http://127.0.0.1:{port}"
        if await endpoint_alive(endpoint):
            if self.pw is None:
                self.pw = await async_playwright().start()
            await self._connect(endpoint, owned=False)
            return f"браузер уже запущен — подключился к {endpoint}"
        executable = executable_path.strip() or find_browser()
        if not executable:
            raise ToolError(
                "не найден Chrome/Chromium/Edge. Укажите путь через BROWSECP_EXECUTABLE "
                "или аргумент executable_path, либо подключитесь к уже запущенному браузеру через browser_connect."
            )
        os.makedirs(PROFILE_DIR, exist_ok=True)
        args = [
            executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,MediaRouter",
        ]
        use_headless = DEFAULT_HEADLESS if headless is None else headless
        if use_headless:
            args.append("--headless=new")
        args.append(url or "about:blank")
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        process = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        deadline = time.monotonic() + LAUNCH_TIMEOUT
        while time.monotonic() < deadline:
            if await endpoint_alive(endpoint, timeout=0.5):
                break
            if process.poll() is not None:
                raise ToolError(f"браузер завершился с кодом {process.returncode} при запуске: {executable}")
            await asyncio.sleep(0.25)
        else:
            process.terminate()
            raise ToolError(f"браузер не открыл CDP на {endpoint} за {LAUNCH_TIMEOUT}s")
        if self.pw is None:
            self.pw = await async_playwright().start()
        await self._connect(endpoint, owned=True, process=process)
        self.executable = executable
        self.headless = use_headless
        version = endpoint_version(endpoint) or {}
        return (
            f"браузер запущен и подключён: {version.get('Browser', '?')}\n"
            f"исполняемый файл: {executable}\nendpoint: {endpoint}\n"
            f"headless: {use_headless}\nпрофиль: {PROFILE_DIR}"
        )

    async def connect(self, cdp_url: str) -> str:
        endpoint = (cdp_url or DEFAULT_ENDPOINT).strip().rstrip("/")
        version = await asyncio.to_thread(endpoint_version, endpoint, 5.0)
        if version is None:
            raise ToolError(
                f"CDPendpoint недоступен: {endpoint}. Запустите браузер с --remote-debugging-port, "
                "например: chrome --remote-debugging-port=9222 --user-data-dir=<папка>"
            )
        if self.pw is None:
            self.pw = await async_playwright().start()
        await self._connect(endpoint, owned=False)
        self.executable = version.get("Browser", "")
        return f"подключено к {endpoint}: {version.get('Browser', '?')} ({version.get('Protocol-Version', '?')})"

    async def close(self, close_browser: bool = True) -> str:
        parts: list[str] = []
        if self.browser is not None:
            try:
                if close_browser and self.owned:
                    await self.browser.close()
                    parts.append("браузер закрыт")
                else:
                    await self.browser.close()
                    parts.append("отключено от браузера (сам браузер остался открытым)")
            except PlaywrightError as exc:
                parts.append(f"ошибка закрытия: {exc}")
        if self.process is not None:
            if close_browser and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                parts.append("процесс браузера завершён")
            elif not close_browser:
                parts.append("процесс браузера оставлен запущенным")
            self.process = None
        if self.pw is not None:
            try:
                await self.pw.stop()
            except PlaywrightError:
                pass
            self.pw = None
        self.browser = None
        self.context = None
        self.current = 0
        self.network.clear()
        return "\n".join(parts) or "браузер не был подключён"

    # ---------- вкладки ----------

    async def pages(self) -> list[Any]:
        await self.ensure()
        assert self.context is not None
        pages = list(self.context.pages)
        if not pages:
            pages.append(await self.context.new_page())
        self.current = max(0, min(self.current, len(pages) - 1))
        return pages

    async def page(self, tab: Optional[int] = None) -> Any:
        pages = await self.pages()
        index = self.current if tab is None else tab
        if index < 0 or index >= len(pages):
            raise ToolError(f"нет вкладки с номером {index}. Доступные номера: 0..{len(pages) - 1}")
        self.current = index
        return pages[index]


STATE = BrowserState()


def safe(message: str) -> str:
    return "ошибка: " + message


mcp = MCPServer(
    "browcp",
    instructions=(
        "Управляет обычным браузером (Chrome/Chromium/Edge) через Chrome DevTools Protocol. "
        "Подключитесь к уже запущенному браузеру через browser_connect (нужен --remote-debugging-port) "
        "или запустите обычный браузер через browser_launch — при первом действии он запускается автоматически. "
        "Вкладки нумеруются с 0 (browser_tabs). Скриншоты сохраняются на диск и возвращают путь, "
        "а не base64. Для чтения DOM используйте browser_dom / browser_query, для всего остального — "
        "browser_evaluate (JavaScript)."
    ),
)


# ---------- подключение и состояние ----------


@mcp.tool()
def browser_status() -> str:
    """Показывает состояние подключения, браузер, endpoint, число вкладок и настроенную папку скриншотов."""
    browser, context = STATE.browser, STATE.context
    connected = bool(browser is not None and context is not None)
    try:
        connected = connected and bool(browser.is_connected())
    except PlaywrightError:
        connected = False
    return fmt(
        {
            "connected": connected,
            "endpoint": STATE.endpoint if connected else None,
            "browser": STATE.executable or (endpoint_version(STATE.endpoint) or {}).get("Browser"),
            "owned_by_browcp": STATE.owned if connected else False,
            "headless": STATE.headless if connected else None,
            "current_tab": STATE.current if connected else None,
            "tabs": len(context.pages) if connected else 0,
            "network_events": len(STATE.network),
            "screenshots_dir": SCREENSHOTS_DIR,
        }
    )


@mcp.tool()
async def browser_launch(
    headless: Optional[bool] = None,
    cdp_port: int = DEFAULT_PORT,
    executable_path: str = "",
    url: str = "",
) -> str:
    """Запускает обычный Chrome/Chromium/Edge с отдельным профилем и подключается к нему по CDP.

    Args:
        headless: True — без окна; по умолчанию BROWSECP_HEADLESS (обычно False, окно видно).
        cdp_port: порт удалённой отладки (по умолчанию 9222).
        executable_path: путь к браузеру; по умолчанию ищется Chrome/Edge автоматически.
        url: страница при запуске (по умолчанию about:blank).
    """
    try:
        return await STATE.launch(headless=headless, cdp_port=cdp_port, executable_path=executable_path, url=url)
    except ToolError as exc:
        return safe(str(exc))
    except (PlaywrightError, OSError) as exc:
        return safe(f"не удалось запустить браузер: {exc}")


@mcp.tool()
async def browser_connect(cdp_url: str = DEFAULT_ENDPOINT) -> str:
    """Подключается к уже запущенному браузеру с --remote-debugging-port.

    Args:
        cdp_url: CDP-адрес, например http://127.0.0.1:9222.
    """
    try:
        return await STATE.connect(cdp_url)
    except ToolError as exc:
        return safe(str(exc))
    except PlaywrightError as exc:
        return safe(f"ошибка подключения по CDP: {exc}")


@mcp.tool()
async def browser_close(close_browser: bool = True) -> str:
    """Отключается от браузера; если браузер запущен самим browcp — завершает его процесс.

    Args:
        close_browser: False — только отключиться, оставив браузер открытым.
    """
    return await STATE.close(close_browser=close_browser)


@mcp.tool()
async def browser_tabs() -> str:
    """Список открытых вкладок с номерами (0-based), заголовками и URL."""
    try:
        pages = await STATE.pages()
        result = []
        for index, page in enumerate(pages):
            result.append(
                {
                    "tab": index,
                    "title": await page.title(),
                    "url": page.url,
                    "current": index == STATE.current,
                }
            )
        return fmt(result)
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_new_tab(url: str = "about:blank") -> str:
    """Открывает новую вкладку и делает её текущей.

    Args:
        url: адрес страницы.
    """
    try:
        await STATE.ensure()
        assert STATE.context is not None
        page = await STATE.context.new_page()
        if url and url != "about:blank":
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        STATE.current = len(STATE.context.pages) - 1
        return f"открыта вкладка {STATE.current}: {page.url}\nзаголовок: {await page.title()}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_select_tab(tab: int) -> str:
    """Делает вкладку с указанным номером текущей.

    Args:
        tab: номер вкладки из browser_tabs (с нуля).
    """
    try:
        page = await STATE.page(tab)
        return f"текущая вкладка {tab}: {page.url}\nзаголовок: {await page.title()}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_close_tab(tab: Optional[int] = None) -> str:
    """Закрывает вкладку (по умолчанию текущую).

    Args:
        tab: номер вкладки из browser_tabs.
    """
    try:
        pages = await STATE.pages()
        index = STATE.current if tab is None else tab
        if index < 0 or index >= len(pages):
            raise ToolError(f"нет вкладки с номером {index}")
        url = pages[index].url
        await pages[index].close()
        remaining = len(STATE.context.pages) if STATE.context else 0
        STATE.current = max(0, min(index, remaining - 1))
        if remaining == 0 and STATE.context is not None:
            await STATE.context.new_page()
            STATE.current = 0
        return f"закрыта вкладка {index} ({url}); осталось {max(remaining, 1)}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


# ---------- навигация ----------


@mcp.tool()
async def browser_navigate(
    url: str,
    tab: Optional[int] = None,
    wait_until: str = "load",
    timeout_ms: int = 30000,
) -> str:
    """Открывает URL в текущей (или указанной) вкладке.

    Args:
        url: адрес страницы.
        tab: номер вкладки; по умолчанию текущая.
        wait_until: domcontentloaded | load | networkidle | commit.
        timeout_ms: таймаут навигации в миллисекундах.
    """
    try:
        page = await STATE.page(tab)
        response = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        return fmt(
            {
                "url": page.url,
                "title": await page.title(),
                "status": response.status if response else None,
                "tab": STATE.current,
            }
        )
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_history(action: str = "back", tab: Optional[int] = None) -> str:
    """Навигация по истории: back / forward / reload.

    Args:
        action: back, forward или reload.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        if action == "back":
            await page.go_back(wait_until="domcontentloaded")
        elif action == "forward":
            await page.go_forward(wait_until="domcontentloaded")
        elif action == "reload":
            await page.reload(wait_until="domcontentloaded")
        else:
            raise ToolError("action должен быть back, forward или reload")
        return f"{action}: {page.url} | {await page.title()}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


# ---------- чтение страницы ----------


@mcp.tool()
async def browser_screenshot(path: str = "", full_page: bool = True, tab: Optional[int] = None) -> str:
    """Делает PNG-скриншот вкладки, сохраняет на диск и возвращает путь к файлу.

    Args:
        path: куда сохранить; по умолчанию screenshots/<время>.png в папке browcp.
        full_page: True — весь документ, False — только видимая область.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        if not path.strip():
            os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
            name = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}.png"
            path = os.path.join(SCREENSHOTS_DIR, name)
        path = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        await page.screenshot(path=path, full_page=full_page)
        size = os.path.getsize(path)
        return f"скриншот сохранён: {path}\nразмер: {size} байт\nURL: {page.url}"
    except (PlaywrightError, ToolError, OSError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_dom(
    selector: str = "body",
    mode: str = "text",
    tab: Optional[int] = None,
    max_chars: int = MAX_CHARS,
) -> str:
    """Читает DOM: текстовое содержимое, innerHTML, outerHTML или значение элемента.

    Args:
        selector: CSS-селектор (по умолчанию body).
        mode: text (видимый текст), html (innerHTML), outer (outerHTML), value (value поля/элемента).
        tab: номер вкладки; по умолчанию текущая.
        max_chars: лимит вывода.
    """
    try:
        page = await STATE.page(tab)
        locator = page.locator(selector)
        if await locator.count() == 0:
            raise ToolError(f"элементы по селектору «{selector}» не найдены")
        first = locator.first
        if mode == "text":
            value: Any = await first.inner_text()
        elif mode == "html":
            value = await first.inner_html()
        elif mode == "outer":
            value = await first.evaluate("(el) => el.outerHTML")
        elif mode == "value":
            value = await first.input_value()
        else:
            raise ToolError("mode должен быть text, html, outer или value")
        return fmt(value, max_chars)
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_query(
    selector: str,
    limit: int = 20,
    tab: Optional[int] = None,
    max_chars: int = MAX_CHARS,
) -> str:
    """Ищет элементы по CSS-селектору и возвращает их атрибуты и текст.

    Args:
        selector: CSS-селектор, например "a.product" или "button".
        limit: сколько элементов вернуть (по умолчанию 20).
        tab: номер вкладки; по умолчанию текущая.
        max_chars: лимит вывода.
    """
    try:
        page = await STATE.page(tab)
        locator = page.locator(selector)
        count = await locator.count()
        items = []
        for index in range(min(count, max(limit, 0))):
            element = locator.nth(index)
            attrs = await element.evaluate(
                """(el) => ({
                    tag: el.tagName.toLowerCase(),
                    id: el.id || null,
                    class: el.className && typeof el.className === 'string' ? el.className : null,
                    name: el.getAttribute('name'),
                    type: el.getAttribute('type'),
                    href: el.getAttribute('href'),
                    src: el.getAttribute('src'),
                    value: el.getAttribute('value'),
                    placeholder: el.getAttribute('placeholder'),
                    'aria-label': el.getAttribute('aria-label')
                })"""
            )
            attrs["index"] = index
            try:
                attrs["text"] = (await element.inner_text()).strip()[:300]
            except PlaywrightError:
                attrs["text"] = None
            items.append(attrs)
        return fmt({"selector": selector, "found": count, "items": items}, max_chars)
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_evaluate(
    expression: str,
    tab: Optional[int] = None,
    max_chars: int = MAX_CHARS,
) -> str:
    """Выполняет JavaScript в странице и возвращает результат (JSON-сериализуемый).

    Args:
        expression: JS-выражение или функция, например "() => document.title".
        tab: номер вкладки; по умолчанию текущая.
        max_chars: лимит вывода.
    """
    try:
        page = await STATE.page(tab)
        result = await page.evaluate(expression)
        return fmt(result, max_chars)
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_network(limit: int = 30, max_chars: int = MAX_CHARS) -> str:
    """Последние запросы/ответы страницы (метод, URL, статус) — удобно для поиска API.

    Args:
        limit: сколько событий вернуть (по умолчанию 30).
        max_chars: лимит вывода.
    """
    events = list(STATE.network)[-max(limit, 0) :]
    return fmt(events, max_chars)


# ---------- действия ----------


@mcp.tool()
async def browser_click(
    selector: str = "",
    text: str = "",
    index: int = 0,
    tab: Optional[int] = None,
    timeout_ms: int = 5000,
    button: str = "left",
) -> str:
    """Кликает по элементу: по CSS-селектору или по видимому тексту.

    Args:
        selector: CSS-селектор (используется, если text пуст).
        text: видимый текст элемента — имеет приоритет над selector.
        index: какой из совпавших элементов взять (с нуля).
        tab: номер вкладки; по умолчанию текущая.
        timeout_ms: таймаут ожидания элемента.
        button: left, right или middle.
    """
    try:
        if not selector.strip() and not text.strip():
            raise ToolError("укажите selector или text")
        page = await STATE.page(tab)
        locator = page.get_by_text(text, exact=False) if text.strip() else page.locator(selector)
        if await locator.count() == 0:
            raise ToolError(f"ничего не найдено: {('text=' + text) if text.strip() else ('selector=' + selector)}")
        await locator.nth(index).click(timeout=timeout_ms, button=button)
        return f"клик выполнен: {('text=' + text) if text.strip() else ('selector=' + selector)} [#{index}]\nURL: {page.url}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_fill(
    selector: str,
    value: str,
    tab: Optional[int] = None,
    timeout_ms: int = 5000,
) -> str:
    """Вводит текст в input / textarea / contenteditable (предварительно очищая поле).

    Args:
        selector: CSS-селектор поля.
        value: текст для ввода.
        tab: номер вкладки; по умолчанию текущая.
        timeout_ms: таймаут ожидания элемента.
    """
    try:
        page = await STATE.page(tab)
        await page.locator(selector).first.fill(value, timeout=timeout_ms)
        return f"введено в «{selector}»: {value[:200]}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_press(key: str, tab: Optional[int] = None) -> str:
    """Нажимает клавишу/комбинацию, например Enter, Tab, Control+A, Escape.

    Args:
        key: клавиша в формате Playwright keyboard.press.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        await page.keyboard.press(key)
        return f"нажато: {key}\nURL: {page.url}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_select(
    selector: str,
    values: list[str],
    tab: Optional[int] = None,
) -> str:
    """Выбирает вариант(ы) в <select>.

    Args:
        selector: CSS-селектор select.
        values: значения option для выбора.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        await page.locator(selector).first.select_option(values)
        return f"выбрано в «{selector}»: {values}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_hover(selector: str, tab: Optional[int] = None) -> str:
    """Наводит курсор на элемент (для меню, tooltip и т.п.).

    Args:
        selector: CSS-селектор.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        await page.locator(selector).first.hover()
        return f"курсор наведён на «{selector}»"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_wait(
    selector: str = "",
    state: str = "visible",
    timeout_ms: int = 5000,
    tab: Optional[int] = None,
) -> str:
    """Ждёт появления элемента или просто выдерживает паузу.

    Args:
        selector: CSS-селектор; если пуст — просто пауза timeout_ms.
        state: visible, hidden, attached, detached.
        timeout_ms: таймаут/пауза в миллисекундах.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        if selector.strip():
            await page.locator(selector).first.wait_for(state=state, timeout=timeout_ms)
            return f"элемент «{selector}» достиг состояния {state}"
        await page.wait_for_timeout(timeout_ms)
        return f"пауза {timeout_ms} мс"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_scroll(
    selector: str = "",
    delta_y: int = 600,
    delta_x: int = 0,
    tab: Optional[int] = None,
) -> str:
    """Прокручивает страницу или подскроллит к элементу.

    Args:
        selector: если задан — элемент прокручивается в видимую область.
        delta_y: вертикальный сдвиг колеса мыши (положительный — вниз).
        delta_x: горизонтальный сдвиг.
        tab: номер вкладки; по умолчанию текущая.
    """
    try:
        page = await STATE.page(tab)
        if selector.strip():
            await page.locator(selector).first.scroll_into_view_if_needed()
            detail = f"элемент «{selector}» в видимой области"
        else:
            await page.mouse.wheel(delta_x, delta_y)
            detail = f"прокрутка на dx={delta_x}, dy={delta_y}"
        return f"{detail}\nscrollY: {await page.evaluate('window.scrollY')}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


# ---------- cookie ----------


@mcp.tool()
async def browser_cookies(url: str = "", tab: Optional[int] = None) -> str:
    """Возвращает cookie браузера (все или для указанного URL) — можно скормить htcp.

    Args:
        url: фильтр по URL; пусто — все cookie.
        tab: номер вкладки; по умолчанию текущая (нужен только для проверки подключения).
    """
    try:
        await STATE.page(tab)
        assert STATE.context is not None
        cookies = await STATE.context.cookies(url or None)
        return fmt(cookies)
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


@mcp.tool()
async def browser_set_cookies(cookies: list[dict]) -> str:
    """Добавляет cookie в контекст браузера.

    Args:
        cookies: список словарей cookie (name, value, url или domain/path), как в Playwright.
    """
    try:
        await STATE.ensure()
        assert STATE.context is not None
        await STATE.context.add_cookies(cookies)
        return f"добавлено cookie: {len(cookies)}"
    except (PlaywrightError, ToolError) as exc:
        return safe(str(exc))


def shutdown() -> None:
    if STATE.process is not None and STATE.process.poll() is None:
        STATE.process.terminate()


import atexit

atexit.register(shutdown)


if __name__ == "__main__":
    mcp.run(transport="stdio")
