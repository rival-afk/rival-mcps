#!/usr/bin/env sh
# rival-mcps: выборочная установка MCP-серверов (curl | sh).
#
#   curl -fsSL https://raw.githubusercontent.com/rival-afk/rival-mcps/main/install.sh | sh -s -- browcp htcp
#   curl -fsSL .../install.sh | sh -s -- all
#
# Выбор серверов: аргументы (browcp/htcp/pycp/all) или переменная RIVAL_MCPS="browcp,htcp".
set -eu

REPO_URL=${RIVAL_MCPS_REPO:-https://github.com/rival-afk/rival-mcps.git}
DEST=${RIVAL_MCPS_DIR:-$HOME/.local/share/rival-mcps}
PY=${PYTHON:-python3}
SELECTION=${RIVAL_MCPS:-}
LOCAL=0
NO_REGISTER=${RIVAL_MCPS_NO_REGISTER:-0}
USE_VENV=1
case "$RIVAL_MCPS_SYSTEM" in
    1|true|yes) USE_VENV=0 ;;
esac

usage() {
    cat <<'EOF'
install.sh [browcp] [htcp] [pycp] [all]
  --dir PATH      куда положить репозиторий (по умолчанию ~/.local/share/rival-mcps)
  --python PATH   интерпретатор (по умолчанию python3)
  --local         записать конфиг в текущую папку вместо ~/.config/opencode
  --system        не создавать venv, ставить зависимости в PY
  --no-register   только скачать и установить зависимости, не трогать конфиг
  -h, --help      показать эту справку
Переменные: RIVAL_MCPS="browcp,htcp", RIVAL_MCPS_DIR, RIVAL_MCPS_REPO, PYTHON
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        browcp|htcp|pycp|all) SELECTION="$SELECTION $1" ;;
        --dir) DEST=$2; shift; shift; continue ;;
        --python) PY=$2; shift; shift; continue ;;
        --local) LOCAL=1; shift ;;
        --system) USE_VENV=0; shift ;;
        --no-register) NO_REGISTER=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "неизвестный аргумент: $1" >&2; usage >&2; exit 1 ;;
    esac
    shift || true
done

if [ -z "$SELECTION" ]; then
    SELECTION="all"
fi
# Разделяем и по пробелам, и по запятым/точке с запятой — без внешних утилит.
OLDIFS=$IFS
IFS=' ,;'
normalized=""
for candidate in $SELECTION; do
    normalized="$normalized $candidate"
done
IFS=$OLDIFS
SELECTION=$normalized

NAMES=""
for candidate in $SELECTION; do
    case "$candidate" in
        all) NAMES="browcp htcp pycp" ;;
        browcp|htcp|pycp)
            case " $NAMES " in *" $candidate "*) ;; *) NAMES="$NAMES $candidate" ;; esac
            ;;
        *) echo "неизвестный сервер: $candidate (доступны browcp, htcp, pycp, all)" >&2; exit 1 ;;
    esac
done

if ! command -v git >/dev/null 2>&1; then
    echo "git не найден — установите git и повторите" >&2
    exit 1
fi

if [ -d "$DEST/.git" ]; then
    echo "rival-mcps: обновляю $DEST"
    git -C "$DEST" pull --ff-only || echo "rival-mcps: не удалось обновить (локальные правки?) — оставляю как есть" >&2
else
    echo "rival-mcps: клонирую $REPO_URL -> $DEST"
    mkdir -p "$(dirname "$DEST")"
    git clone --depth 1 "$REPO_URL" "$DEST"
fi
DEST=$(cd "$DEST" && pwd -P)

if [ "$USE_VENV" -eq 1 ]; then
    if [ ! -x "$DEST/.venv/bin/python" ]; then
        echo "rival-mcps: создаю venv"
        "$PY" -m venv "$DEST/.venv"
    fi
    PY_EXE="$DEST/.venv/bin/python"
else
    PY_EXE=$PY
fi

for name in $NAMES; do
    echo "rival-mcps: ставлю зависимости $name"
    "$PY_EXE" -m pip install --disable-pip-version-check -r "$DEST/$name/requirements.txt"
done

if [ "$NO_REGISTER" -eq 0 ]; then
    if [ "$LOCAL" -eq 1 ]; then
        CONFIG_DIR=$(pwd -P)
    else
        CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
    fi
    mkdir -p "$CONFIG_DIR"
    CONFIG="$CONFIG_DIR/opencode.jsonc"
    if [ ! -f "$CONFIG" ]; then
        cat > "$CONFIG" <<'EOF'
{
  "$schema": "https://opencode.ai",
  "mcp": { "servers": {} }
}
EOF
    fi
    for name in $NAMES; do
        "$PY_EXE" "$DEST/merge_mcp_config.py" add "$CONFIG" "$name" "$PY_EXE" "$DEST/$name/server.py" "$DEST/$name"
    done
    echo "rival-mcps: зарегистрировано в $CONFIG — перезапустите OpenCode"
fi

echo "rival-mcps: готово ($NAMES). Папка: $DEST"
