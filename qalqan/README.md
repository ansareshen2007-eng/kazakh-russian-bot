# QALQAN — щит и меч против вербовки студентов в дропперы

Прототип для конкурса ORTAQ 2026 («Заң мен тәртіп», АУЭС).

- **Щит** — Telegram-бот: студент пересылает подозрительную вакансию → бот оценивает риск дропперства и объясняет, чем это грозит по закону и что делать.
- **Меч** — панель для полиции и банков: обезличенные сигналы из Щита связываются в граф, видно, какие объявления ведут к одним и тем же людям.

> ⚠️ Все данные в панели Меча — **вымышленный демо-датасет**. Прототип не пишет реальным людям и не собирает данные из реальных каналов.

---

## 1. Установка (один раз)

### Что нужно поставить

| Программа | Windows | macOS |
|---|---|---|
| **Python 3.12 или 3.13** (не самую новую 3.15 — под неё может не быть готовых пакетов) | python.org → Downloads → Windows installer (64-bit). В первом окне установщика **обязательно отметь галочку «Add python.exe to PATH»** | python.org → Downloads → macOS installer |
| **Git** | git-scm.com → Download for Windows, всё по умолчанию | в терминале `git --version` — macOS сама предложит установить |

Проверка (Windows: открой **PowerShell**; macOS: **Терминал**):

```
python --version
git --version
```

Должно быть `Python 3.12.x` / `3.13.x` и `git version ...`. На macOS вместо `python` пиши `python3`.

### Скачать проект

```
git clone -b claude/qalqan-dropper-protection-9gtexx https://github.com/ansareshen2007-eng/kazakh-russian-bot.git
cd kazakh-russian-bot/qalqan
```

Обновить код позже: `git pull`.

### Виртуальное окружение и пакеты

Виртуальное окружение (`.venv`) — отдельная «коробка» для пакетов этого проекта, чтобы они не мешали другим программам.

**Windows (PowerShell):**
```
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
Если PowerShell пишет «выполнение сценариев отключено» — один раз выполни
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, ответь `Y` и повтори активацию.

**macOS:**
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

После активации в начале строки терминала появится `(.venv)`. **Активировать нужно в каждом новом окне терминала.**

### Файл с секретами `.env`

```
copy .env.example .env      # Windows
cp .env.example .env        # macOS
```

Открой `.env` в Блокноте / TextEdit и заполни три строки:

1. **BOT_TOKEN** — токен бота:
   Telegram → найди **@BotFather** → `/newbot` → придумай имя (например, `QALQAN`) → придумай username, который заканчивается на `bot` (например, `qalqan_shield_bot`; если занят — добавь цифры). BotFather пришлёт токен вида `123456789:AAH...` — вставь его.
   Если токен случайно попал в чужие руки: в @BotFather `/revoke` → выбери бота → получишь новый.

2. **ANTHROPIC_API_KEY** — ключ ИИ:
   зайди на **platform.claude.com** (это отдельный аккаунт, не тот, что на claude.ai) → **Billing** → пополни баланс (на прототип и репетиции хватит $5) → **API Keys** → **Create Key** → скопируй ключ `sk-ant-...` (он показывается один раз).
   Без ключа проект тоже работает — на запасном анализаторе по правилам, просто объяснения будут проще.

3. **HASH_SALT** — случайная строка для шифрования Telegram ID студентов:
   ```
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
   Скопируй результат в `HASH_SALT=`.

> 🔒 `.env` уже добавлен в `.gitignore` — в git он не попадёт. Не присылай его содержимое никому, включая чаты.

### Проверка

```
python -m qalqan.doctor            # без интернета
python -m qalqan.doctor --online   # + проверит токен бота и ключ ИИ
```

В конце должно быть `✅ Всё готово!`. Если есть ❌ — там же написано, что исправить.

---

## 2. Структура

```
qalqan/
  README.md, requirements.txt, .env.example
  qalqan/
    config.py      # загрузка .env
    doctor.py      # проверка окружения
    ...            # анализатор, бот, панель — появятся на следующих этапах
```
