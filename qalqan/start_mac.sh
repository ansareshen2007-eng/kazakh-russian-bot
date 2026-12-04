#!/bin/bash
# =====================================================================
# QALQAN — запуск одной командой (Mac): бот и панель в отдельных окнах Терминала, Telegram — на чате с ботом.
#
#   bash ~/qalqan-demo/qalqan/start_mac.sh            # запустить (прошлый запуск остановится сам)
#   bash ~/qalqan-demo/qalqan/start_mac.sh --stage    # ПЕРЕД ВЫСТУПЛЕНИЕМ: демо-режим + чистая база + проверка
#   bash ~/qalqan-demo/qalqan/start_mac.sh --key      # ввести или заменить ключ ИИ, проверить его и запустить
#   bash ~/qalqan-demo/qalqan/start_mac.sh --normal   # выключить демо-режим (без заготовок для сцены)
#   bash ~/qalqan-demo/qalqan/start_mac.sh --stop     # остановить бота и панель
# =====================================================================

PORT=8501
PANEL_URL="http://localhost:$PORT/graph"
WAIT_BOT=30     # секунд ждём, пока бот выйдет на связь
WAIT_PANEL=60   # секунд ждём панель
AWAKE=7200      # --stage: столько секунд экран не гаснет (2 часа)

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  ✅ %s\n' "$*"; }
warn() { printf '  ⚠️  %s\n' "$*"; }
die()  { printf '\n❌ %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '5,9p' "$0" | sed 's/^# *//'
    exit 1
}

ask_key() {  # ключ ИИ: ввод не виден, в .env идёт через stdin (ни на экран, ни в историю команд), потом проверка
    local value="" tries=0
    echo "  Ключ создаётся на platform.claude.com → API keys → Create key (начинается с sk-ant-)."
    while [ "$tries" -lt 3 ]; do
        tries=$((tries + 1))
        printf '  Вставь ключ (Cmd+V) и нажми Enter. Символы не видны — так и задумано:\n  → '
        IFS= read -r -s value || value=""
        printf '\n'
        if [ -z "$value" ]; then
            warn "пусто — скопируй ключ ещё раз, вставь (Cmd+V) и нажми Enter"
            continue
        fi
        if printf '%s' "$value" | "$VPY" -m qalqan.setenv ANTHROPIC_API_KEY -; then
            value=""
            if "$VPY" -m qalqan.doctor --ai; then
                return 0
            fi
            warn "ключ записан, но ИИ пока не отвечает — причина в строке с ❌. Пока что отвечают правила"
            return 1
        fi
    done
    value=""
    die "Ключ не записан. Запусти эту команду ещё раз."
}

running() { pgrep -f 'qalqan[.]bot|qalqan[./]sword' >/dev/null 2>&1; }

stop_all() {  # Ctrl+C боту и панели; кто не остановился за 5 секунд — принудительно
    local i=0
    if running; then
        pkill -INT -f 'qalqan[.]bot|qalqan[./]sword' 2>/dev/null || true
        while [ "$i" -lt 10 ] && running; do
            sleep 0.5
            i=$((i + 1))
        done
        pkill -9 -f 'qalqan[.]bot|qalqan[./]sword' 2>/dev/null || true
        ok "остановил прошлый запуск"
    fi
    rm -f "$DIR/data/bot_heartbeat.json"
}

open_window() {  # $1 — имя файла, $2 — заголовок окна, $3 — команда
    # Окно Терминала — через .command-файл: macOS открывает такие файлы в Терминале сам,
    # разрешение «Автоматизация» (как для AppleScript) не нужно и спрашивать нечего
    local file="$DIR/data/$1.command"
    mkdir -p "$DIR/data"
    printf '%s\n' '#!/bin/bash' \
        "printf '\\033]0;%s\\007' '$2'" \
        "cd $(printf '%q' "$DIR") && source .venv/bin/activate || exit 1" \
        "clear" \
        "$3" > "$file"
    chmod +x "$file"
    open -a Terminal "$file" || die "Не открылось окно «$2». Запусти вручную в новом окне Терминала: $file"
}

bait_step() {  # ИИ-приманка для сетей из сценария (№1, №3) — чтобы на сцене диалог был виден сразу. $1 — режим
    # Обычный запуск и --key: с ключом — диалог от ИИ (до 3 минут, и только если его ещё нет).
    # --stage: мгновенно, без ИИ и только если приманки нет совсем — перед выступлением время дорого
    if [ "$1" = "--stage" ]; then
        "$VPY" -m qalqan.demo.scenario --bait --quick
    else
        "$VPY" -m qalqan.demo.scenario --bait
    fi
}

bot_state() {  # печатает «online имя_бота» / «lost …» / «off»
    "$VPY" -c 'from qalqan import heartbeat as h; s = h.status(); print(s.state, s.username)' 2>/dev/null || echo off
}

finish() {  # итог одной строкой. $1 — режим, $2 — состояние бота, $3 — сколько было проблем
    # «Готово к показу» — только когда это правда: за 15 минут до выхода читают последнюю строку
    if [ "$3" = 0 ]; then
        say "Готово к показу 🛡️"
        return 0
    fi
    say "Запущено, но не всё в порядке ⚠️  Прочитай строки с ❌ и ⚠️ выше."
    if [ "$2" != "online" ]; then
        echo "  • Бот не на связи. Проверь интернет (лучше — раздача с телефона) и запусти эту команду ещё раз."
        if [ "$1" = "--stage" ]; then
            echo "  • Не выходит, а выступать пора — показывай через План Б: кнопки «📨 №1…» в панели (SCRIPT.md, раздел 4)."
        fi
    fi
}

main() {
    set -Eeuo pipefail
    trap 'printf "\n❌ Что-то пошло не так (строка %s). Пришли в чат последние строки отсюда.\n" "$LINENO" >&2' ERR
    [ "$(uname -s)" = "Darwin" ] || die "Этот скрипт — для Mac. На другом компьютере запускай вручную (README)."
    DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    VPY="$DIR/.venv/bin/python"
    [ -x "$VPY" ] || die "Сначала установка: bash $DIR/setup_mac.sh"
    cd "$DIR"

    local mode="${1:-}" problems=0
    case "$mode" in
        "") ;;
        --stage)
            say "Подготовка к выступлению"
            "$VPY" -m qalqan.setenv DEMO_MODE true
            ;;
        --normal)
            "$VPY" -m qalqan.setenv DEMO_MODE false
            ;;
        --key)
            say "Ключ ИИ (Anthropic)"
            ask_key || problems=$((problems + 1))
            mode=""  # дальше — обычный запуск: бот и панель перечитают .env с новым ключом
            ;;
        --stop)
            stop_all
            say "Бот и панель остановлены."
            exit 0
            ;;
        *) usage ;;
    esac

    if [ "$mode" != "--stage" ]; then
        say "ИИ-приманка для сцены (сети №1 и №3)"
        if ! bait_step "$mode"; then
            warn "ИИ-приманка не подготовлена — причина в строке с ❌ выше"
            problems=$((problems + 1))
        fi
    fi

    say "Запуск QALQAN"
    stop_all
    if [ "$mode" = "--stage" ]; then
        "$VPY" -m qalqan.demo.load --wipe-all >/dev/null
        ok "база чистая: только вымышленный демо-датасет, сигналы с репетиции удалены"
        bait_step "$mode" || problems=$((problems + 1))
        if ! "$VPY" -m qalqan.doctor --online; then
            warn "doctor нашёл проблемы — смотри пункты с ❌ выше"
            problems=$((problems + 1))
        fi
    fi

    open_window bot "QALQAN · Щит (бот)" "python -m qalqan.bot"
    open_window panel "QALQAN · Меч (панель)" "python -m qalqan.sword --no-browser"
    ok "открыл два окна Терминала: бот и панель"

    echo "  Жду, пока бот выйдет на связь…"
    local state="off" user="" i=0
    while [ "$i" -lt "$WAIT_BOT" ]; do
        read -r state user <<<"$(bot_state)" || true
        [ "$state" = "online" ] && break
        sleep 1
        i=$((i + 1))
    done
    if [ "$state" = "online" ]; then
        ok "бот на связи: @$user"
        if open "tg://resolve?domain=$user" >/dev/null 2>&1; then
            ok "открыл чат с ботом в Telegram"
        else
            warn "Telegram для Mac не найден — поставь его из App Store и открой чат с @$user"
            problems=$((problems + 1))
        fi
    else
        warn "бот не вышел на связь за $WAIT_BOT сек — посмотри окно «QALQAN · Щит»: там написана причина"
        problems=$((problems + 1))
    fi

    echo "  Жду панель…"
    i=0
    until curl -fs -o /dev/null "http://localhost:$PORT/_stcore/health"; do
        sleep 1
        i=$((i + 1))
        [ "$i" -lt "$WAIT_PANEL" ] || die "Панель не запустилась — посмотри окно «QALQAN · Меч»."
    done
    open "$PANEL_URL"
    ok "панель открыта: $PANEL_URL"

    finish "$mode" "$state" "$problems"
    if [ "$mode" = "--stage" ]; then
        if command -v caffeinate >/dev/null 2>&1; then
            nohup caffeinate -di -t "$AWAKE" >/dev/null 2>&1 &
            ok "экран не погаснет $((AWAKE / 3600)) часа"
        fi
        echo "  • Сценарий и чек-лист: $DIR/qalqan/demo/SCRIPT.md"
        echo "  • Telegram — на левую половину экрана: кликни по нему и нажми Fn+Control+←"
        echo "  • Браузер с панелью — на правую: Fn+Control+→"
        echo "  • Под заголовком панели должно быть «🤖 бот на связи · … · 🎬 демо-режим»"
        echo "  • Включи «Не беспокоить» (Пункт управления → Фокусирование), чтобы уведомления не вылезли на проектор"
        echo "  • Ничего не пересылай боту «на пробу»: проба попадёт в базу. Если всё же переслал — запусти --stage ещё раз"
    fi
    echo "  Остановить всё: bash $DIR/start_mac.sh --stop"
}

if [ "${QALQAN_SOURCE_ONLY:-}" != "1" ]; then
    main "$@"
fi
