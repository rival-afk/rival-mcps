#!/usr/bin/env python3
"""Добавляет/удаляет запись MCP-сервера в opencode.json / opencode.jsonc.

Сохраняет комментарии и форматирование конфига (JSONC). Используется
install.sh / install.ps1 для выборочной регистрации серверов rival-mcps.

Usage:
    python merge_mcp_config.py add <config> <name> <python_exe> <server.py> <dest_dir>
    python merge_mcp_config.py remove <config> <name>
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Optional


def mask_jsonc(text: str) -> str:
    """Заменить комментарии и завершающие запятые пробелами, сохранив длину текста."""
    out = list(text)
    i, n = 0, len(text)
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            out[i] = out[i + 1] = " "
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            if i < n:
                out[i] = out[i + 1] = " "
                i += 2
            continue
        i += 1
    masked = "".join(out)
    while True:
        match = re.search(r",(\s*[}\]])", masked)
        if not match:
            break
        idx = match.start()
        masked = masked[:idx] + " " + masked[idx + 1 :]
    return masked


def matching_brace(masked: str, open_idx: int) -> Optional[int]:
    depth = 0
    in_string = False
    escaped = False
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def find_key_object(masked: str, key: str, start: int, end: int):
    match = re.search(r'"' + re.escape(key) + r'"\s*:\s*\{', masked[start:end])
    if not match:
        return None
    abs_start = start + match.start()
    open_idx = masked.index("{", abs_start, end)
    close_idx = matching_brace(masked, open_idx)
    if close_idx is None or close_idx > end:
        return None
    return abs_start, open_idx, close_idx


def last_nonspace(text: str, start: int, end: int) -> int:
    i = end - 1
    while i >= start and text[i].isspace():
        i -= 1
    return i


def indent_inside(text: str, open_idx: int) -> str:
    line_start = text.rfind("\n", 0, open_idx) + 1
    prefix = text[line_start:open_idx]
    match = re.match(r"[ \t]*", prefix)
    base = match.group(0) if match else ""
    return base + "  "


def format_value(value: dict, indent: str) -> str:
    lines = json.dumps(value, ensure_ascii=False, indent=2).splitlines()
    return lines[0] + "\n" + "\n".join(indent + line for line in lines[1:])


def add_or_replace_member(text: str, masked: str, open_idx: int, close_idx: int, key: str, value: dict) -> str:
    indent = indent_inside(text, open_idx)
    value_txt = format_value(value, indent)
    existing = find_key_object(masked, key, open_idx, close_idx + 1)
    if existing is not None:
        _, val_open, val_close = existing
        return text[:val_open] + value_txt + text[val_close + 1 :]
    idx = last_nonspace(masked, open_idx + 1, close_idx)
    if idx < open_idx + 1:
        insert_at = open_idx + 1
        addition = "\n" + indent + '"' + key + '": ' + value_txt
    else:
        insert_at = idx + 1
        prefix = "" if masked[idx] == "," else ","
        addition = prefix + "\n" + indent + '"' + key + '": ' + value_txt
    return text[:insert_at] + addition + text[insert_at:]


def remove_member(text: str, masked: str, open_idx: int, close_idx: int, key: str) -> str:
    found = find_key_object(masked, key, open_idx, close_idx + 1)
    if found is None:
        return text
    key_start, _, val_close = found
    end = val_close + 1
    # забираем запятую сразу после удаляемого значения, если она есть
    while end < len(masked) and masked[end].isspace():
        end += 1
    if end < len(masked) and masked[end] == ",":
        end += 1
    else:
        # иначе убираем запятую перед ключом (удаляемый элемент был последним)
        prev = last_nonspace(masked, open_idx + 1, key_start)
        if prev > open_idx and masked[prev] == ",":
            key_start = prev
    return text[:key_start] + text[end:]


def load(path: str) -> tuple[str, str, dict]:
    # utf-8-sig: конфиг, записанный Windows PowerShell 5.1, может иметь BOM
    with open(path, "r", encoding="utf-8-sig") as fh:
        text = fh.read()
    masked = mask_jsonc(text)
    data = json.loads(masked)
    if not isinstance(data, dict):
        raise ValueError("корень конфига должен быть JSON-объектом")
    return text, masked, data


def save(path: str, text: str) -> None:
    json.loads(mask_jsonc(text))  # проверяем валидность результата
    tmp = path + ".rival.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def servers_bounds(text: str, masked: str, create: bool) -> Optional[tuple[int, int]]:
    root_open = masked.find("{")
    root_close = matching_brace(masked, root_open) if root_open >= 0 else None
    if root_close is None:
        raise ValueError("не найден корневой объект JSON")
    mcp = find_key_object(masked, "mcp", root_open, root_close + 1)
    if mcp is None:
        if not create:
            return None
        text = add_or_replace_member(text, masked, root_open, root_close, "mcp", {"servers": {}})
        masked = mask_jsonc(text)
        mcp = find_key_object(masked, "mcp", root_open, matching_brace(masked, root_open) + 1)
    assert mcp is not None
    _, mcp_open, mcp_close = mcp
    servers = find_key_object(masked, "servers", mcp_open, mcp_close + 1)
    if servers is None:
        if not create:
            return None
        text = add_or_replace_member(text, masked, mcp_open, mcp_close, "servers", {})
        masked = mask_jsonc(text)
        mcp = find_key_object(masked, "mcp", root_open, matching_brace(masked, root_open) + 1)
        assert mcp is not None
        servers = find_key_object(masked, "servers", mcp[1], mcp[2])
    assert servers is not None
    return servers[1], servers[2], text, masked  # type: ignore[return-value]


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 1
    action = sys.argv[1]
    try:
        if action == "add":
            if len(sys.argv) < 7:
                print("usage: add <config> <name> <python_exe> <server.py> <dest_dir>", file=sys.stderr)
                return 1
            config, name, python_exe, server_py, dest_dir = sys.argv[2:7]
            text, masked, _ = load(config)
            bounds = servers_bounds(text, masked, create=True)
            assert bounds is not None
            s_open, s_close, text, masked = bounds
            entry = {
                "type": "local",
                "command": [python_exe.replace("\\", "/"), server_py.replace("\\", "/")],
                "cwd": dest_dir.replace("\\", "/"),
                # mcp>=2.3.0 говорит только на ревизии 2026-07-28
                "protocol": "2026-07-28",
            }
            save(config, add_or_replace_member(text, masked, s_open, s_close, name, entry))
            print(f"{name}: записан в конфиг {config}")
        elif action == "remove":
            if len(sys.argv) < 4:
                print("usage: remove <config> <name>", file=sys.stderr)
                return 1
            config, name = sys.argv[2:4]
            text, masked, _ = load(config)
            bounds = servers_bounds(text, masked, create=False)
            if bounds is None:
                print(f"{name}: в конфиге нет раздела servers")
                return 0
            s_open, s_close, text, masked = bounds
            save(config, remove_member(text, masked, s_open, s_close, name))
            print(f"{name}: удалён из конфига {config}")
        else:
            print(f"неизвестное действие: {action}", file=sys.stderr)
            return 1
    except Exception as exc:
        print(f"ошибка конфига: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
