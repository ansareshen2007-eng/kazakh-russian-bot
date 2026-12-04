#!/bin/bash
# =====================================================================
# QALQAN — установка на Mac одной командой: Терминал сам всё скачает и настроит.
#
# Вставь в Терминал одну строку (и в первый раз, и чтобы обновить):
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/ansareshen2007-eng/kazakh-russian-bot/refs/heads/claude/qalqan-dropper-protection-9gtexx/qalqan/setup_mac.sh)"
# Если проект уже скачан, можно и так:
#   bash ~/qalqan-demo/qalqan/setup_mac.sh
#
# Что делает (повторный запуск безопасен — готовое пропускается):
#   1. скачивает проект в ~/qalqan-demo или обновляет его;
#   2. ставит Python 3.13 с python.org, если его нет (проверяет подпись; macOS попросит пароль от Mac);
#   3. создаёт окружение .venv и ставит пакеты;
#   4. создаёт .env и спрашивает токен бота и ключ ИИ прямо здесь (символы не видны);
#   5. проверяет всё (doctor --online, тесты) и загружает вымышленный демо-датасет.
# Токен и ключ записываются только в файл .env на этом Mac и никуда не отправляются.
# =====================================================================

REPO_URL="https://github.com/ansareshen2007-eng/kazakh-russian-bot.git"
BRANCH="claude/qalqan-dropper-protection-9gtexx"
DEFAULT_REPO="$HOME/qalqan-demo"
PY_VERSION="3.13"
PY_VERSION_RE='3\.13'
PY_FTP="${QALQAN_PY_FTP:-https://www.python.org/ftp/python/}"  # QALQAN_PY_FTP — только для тестов
PY_SIGNER="Developer ID Installer: Python Software Foundation"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  ✅ %s\n' "$*"; }
warn() { printf '  ⚠️  %s\n' "$*"; }
die()  { printf '\n❌ %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------
is_py313() {  # это Python 3.13 с рабочими ssl и venv?
    [ -n "$1" ] && [ -x "$1" ] &&
        "$1" -c 'import ssl, sys, venv; sys.exit(sys.version_info[:2] != (3, 13))' >/dev/null 2>&1
}

find_python() {
    local c
    for c in "/Library/Frameworks/Python.framework/Versions/$PY_VERSION/bin/python$PY_VERSION" \
             "/opt/homebrew/bin/python$PY_VERSION" "/usr/local/bin/python$PY_VERSION" \
             "$(command -v "python$PY_VERSION" 2>/dev/null || true)"; do
        if is_py313 "$c"; then
            echo "$c"
            return 0
        fi
    done
    return 1
}

latest_python() {  # самая новая 3.13.x, у которой на python.org есть установщик для Mac
    local listing v
    listing="$(curl -fsSL --max-time 30 "$PY_FTP")" || return 1
    for v in $(printf '%s\n' "$listing" | grep -oE "$PY_VERSION_RE\.[0-9]+/" | tr -d / | sort -u -t. -k3,3nr); do
        if curl -fsIL --max-time 20 -o /dev/null "$PY_FTP$v/python-$v-macos11.pkg"; then
            echo "$v"
            return 0
        fi
    done
    return 1
}

install_python() {
    local v tmp pkg signature
    v="$(latest_python)" || die "Не нашёл установщик Python $PY_VERSION на python.org. Проверь интернет и запусти команду ещё раз."
    tmp="$(mktemp -d)"
    pkg="$tmp/python-$v-macos11.pkg"
    echo "  Скачиваю Python $v с python.org…"
    curl -fL --progress-bar -o "$pkg" "$PY_FTP$v/python-$v-macos11.pkg" || die "Не скачалось. Проверь интернет и запусти ещё раз."
    signature="$(pkgutil --check-signature "$pkg" 2>&1 || true)"
    case "$signature" in
        *"$PY_SIGNER"*) ok "подпись Python Software Foundation на месте" ;;
        *) rm -rf "$tmp"; die "У скачанного файла нет подписи Python Software Foundation — ставить не буду." ;;
    esac
    echo
    echo "  Ставлю Python. macOS спросит Password — это пароль от твоего Mac."
    echo "  Вводи вслепую (символы не видны, так и задумано) и нажми Enter."
    sudo installer -pkg "$pkg" -target / || die "Python не установился (неверный пароль?). Запусти команду ещё раз."
    rm -rf "$tmp"
}

# ---------------------------------------------------------------------
# Секреты: спрашиваем в Терминале, сразу пишем в .env, на экран не выводим
# ---------------------------------------------------------------------
ask_secret() {  # $1 — имя в .env, $2 — подсказка, $3 — если не пусто: Enter без текста = пропустить
    local name="$1" prompt="$2" skip="${3:-}" value="" tries=0
    while [ "$tries" -lt 3 ]; do
        tries=$((tries + 1))
        printf '  %s\n  → ' "$prompt"
        IFS= read -r -s value || value=""
        printf '\n'
        if [ -z "$value" ]; then
            if [ -n "$skip" ]; then
                warn "пропускаю: $skip"
                return 0
            fi
            warn "пусто — вставь (Cmd+V) и нажми Enter"
            continue
        fi
        if printf '%s' "$value" | "$VPY" -m qalqan.setenv "$name" -; then
            value=""
            return 0
        fi
    done
    value=""
    die "Не получилось записать $name. Запусти команду ещё раз."
}

need_git() {
    # На Mac /usr/bin/git есть всегда, но без «инструментов командной строки» это заглушка, и `command -v git`
    # её не отличит. Поэтому проверяем, что git правда запускается
    git --version >/dev/null 2>&1 && return 0
    xcode-select --install >/dev/null 2>&1 || true
    die "Нет git. macOS сейчас предложит поставить «инструменты командной строки» — нажми «Установить», дождись конца и запусти эту команду ещё раз."
}

settings_ok() {  # $1 — выражение на Python про settings
    "$VPY" -c "import sys; from qalqan.config import settings, BOT_TOKEN_RE; sys.exit(0 if ($1) else 1)" >/dev/null 2>&1
}

# ---------------------------------------------------------------------
main() {
    set -Eeuo pipefail
    trap 'printf "\n❌ Что-то пошло не так (строка %s). Пришли в чат последние строки отсюда — токена в них нет.\n" "$LINENO" >&2' ERR
    [ "$(uname -s)" = "Darwin" ] || die "Этот скрипт — для Mac. Для Windows смотри README, раздел «Установка»."

    say "1/5 Код проекта"
    need_git
    local self="${BASH_SOURCE[0]:-}"  # при запуске через bash -c "$(curl …)" файла нет — тогда ~/qalqan-demo
    if [ -f "$self" ] && [ "$(basename "$self")" = "setup_mac.sh" ] && [ -f "$(dirname "$self")/requirements.txt" ]; then
        DIR="$(cd "$(dirname "$self")" && pwd)"
    else
        DIR="$DEFAULT_REPO/qalqan"
    fi
    local repo
    repo="$(dirname "$DIR")"
    if [ -d "$repo/.git" ]; then
        if git -C "$repo" pull --ff-only --quiet; then
            ok "код обновлён: $repo"
        else
            warn "не смог обновить код (нет интернета?) — работаю с тем, что уже скачано"
        fi
    elif [ -e "$repo" ]; then
        die "Папка $repo уже есть, но это не проект QALQAN. Переименуй или удали её и запусти команду ещё раз."
    else
        git clone --quiet -b "$BRANCH" "$REPO_URL" "$repo"
        ok "скачал проект в $repo"
    fi
    cd "$DIR"

    say "2/5 Python $PY_VERSION"
    local py
    if ! py="$(find_python)"; then
        install_python
        py="$(find_python)" || die "Python $PY_VERSION не нашёлся после установки. Пришли этот вывод в чат."
    fi
    ok "$("$py" --version) — $py"

    say "3/5 Окружение .venv и пакеты"
    VPY="$DIR/.venv/bin/python"
    if is_py313 "$VPY"; then
        ok "окружение .venv уже есть"
    else
        rm -rf "$DIR/.venv"
        "$py" -m venv "$DIR/.venv"
        ok "создал .venv"
    fi
    echo "  Ставлю пакеты, 1–3 минуты (бегут строки — это нормально)…"
    "$VPY" -m pip install --disable-pip-version-check -r requirements.txt
    ok "пакеты стоят"

    say "4/5 Настройки (.env)"
    if [ ! -f .env ]; then
        cp .env.example .env
        ok "создал .env"
    fi
    if settings_ok "BOT_TOKEN_RE.fullmatch(settings.bot_token)"; then
        ok "токен бота уже записан"
    else
        echo "  Нужен токен бота: Telegram → @BotFather → сообщение с токеном твоего QALQAN-бота → скопируй токен."
        ask_secret BOT_TOKEN "Вставь токен (Cmd+V) и нажми Enter. Символы не видны — так и задумано:"
    fi
    if settings_ok "settings.anthropic_api_key"; then
        ok "ключ ИИ уже записан"
    else
        echo "  Ключ ИИ: platform.claude.com → API keys → Create key (начинается с sk-ant-)."
        ask_secret ANTHROPIC_API_KEY "Вставь ключ (Cmd+V) и нажми Enter. Нет ключа — просто Enter:" \
            "без ключа отвечают правила; ключ можно ввести потом: bash $DIR/start_mac.sh --key"
    fi

    say "5/5 Проверка"
    "$VPY" -m qalqan.doctor --online || warn "doctor нашёл проблемы — смотри пункты с ❌ выше"
    echo
    echo "  Тесты (около минуты)…"
    if "$VPY" -m pytest -p no:cacheprovider; then
        ok "тесты прошли"
    else
        warn "часть тестов упала — пришли этот вывод в чат"
    fi
    "$VPY" -m qalqan.demo.load >/dev/null
    ok "загрузил вымышленный демо-датасет (80 объявлений, 4 сети)"

    say "Готово! 🛡️"
    echo "  Запустить бота и панель:   bash $DIR/start_mac.sh"
    echo "  Перед выступлением:        bash $DIR/start_mac.sh --stage"
    echo "  Ввести или заменить ключ ИИ: bash $DIR/start_mac.sh --key"
    echo "  Обновить и проверить всё:  bash $DIR/setup_mac.sh"
}

# QALQAN_SOURCE_ONLY=1 — только загрузить функции (для тестов). Весь скрипт читается целиком до запуска,
# поэтому `bash -c "$(curl …)"` не выполнит недокачанную половину.
if [ "${QALQAN_SOURCE_ONLY:-}" != "1" ]; then
    main "$@"
fi
