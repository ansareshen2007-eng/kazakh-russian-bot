"""QALQAN · Меч — панель для полиции и банков (Streamlit).

Запуск:  python -m qalqan.sword          (откроется браузер; остановить — Ctrl+C)
Страницы: Сигналы · Граф связей · ИИ-приманка (симуляция) · Отчёт.

В панели нет данных студентов: только тексты объявлений, контакты из них и число студентов-«датчиков»
(считается по хэшам, сами Telegram ID нигде не хранятся).
"""
from __future__ import annotations

import sqlite3
import sys
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])  # папка qalqan/ — чтобы `streamlit run` нашёл пакет qalqan
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from qalqan import heartbeat  # noqa: E402
from qalqan.analyzer import llm  # noqa: E402
from qalqan.config import settings  # noqa: E402
from qalqan.db import Database  # noqa: E402
from qalqan.demo import load as demo_load  # noqa: E402
from qalqan.demo import scenario  # noqa: E402
from qalqan.sword import bait_sim, live, report  # noqa: E402
from qalqan.sword.graph import (ADS_FORMS, CATEGORY_RU, KIND_RU, PICK, RISK_ICON, RISK_RU,  # noqa: E402
                                SOURCE_RU, WHERE_RU, Snapshot, build_snapshot, count, fmt_time, graph_chart,
                                local_time, pretty_contact, top_signs)

SIM_LABEL = "СИМУЛЯЦИЯ. В реальности — только по согласованию с полицией"
SIM_BANNER = (
    '<div style="background:#dc3c3d;color:#ffffff;font-weight:800;font-size:1.7rem;line-height:1.25;'
    'padding:16px 20px;border-radius:12px;text-align:center;letter-spacing:.01em;margin:4px 0 10px">'
    f"⚠️ {SIM_LABEL}</div>"
)
CSS = """
<style>
[data-testid="stMainBlockContainer"] { padding-top: 2.6rem; padding-bottom: 3rem; }
[data-testid="stMetricValue"] { font-size: 1.9rem; }
</style>
"""
AVATAR = {"recruiter": "🕴️", "bait": "🎓"}
SCRIPT_PAUSE = 0.6  # секунд между репликами заготовленного диалога — чтобы он «печатался», как живой
NONE_LABEL = "Все сети — кликни по сети на графе или выбери здесь"
SIGNAL_FORMS = ("сигнал", "сигнала", "сигналов")
ENGINE_RU = {"llm": "ИИ", "rules": "правила", "demo": "заготовка"}
PAGES: dict[str, st.Page] = {}


# ---------------------------------------------------------------------------
# Данные
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False, max_entries=8)
def _snapshot(db_path: str, version: tuple[int, int]) -> Snapshot:
    """Сети пересчитываются, только когда в базе что-то изменилось (version)."""
    return build_snapshot(Database(db_path).all_signals())


def load() -> tuple[Database, Snapshot]:
    db = Database()
    return db, _snapshot(str(db.path), db.version())


def _load_live() -> tuple[Database, Snapshot]:
    """Для автообновления: если база на миг недоступна — показываем последние данные, а не ошибку."""
    try:
        data = load()
    except sqlite3.Error:
        data = st.session_state.get("last_good")
        if data is None:
            raise
        st.caption("⚠️ База на секунду недоступна — показываю последние данные.")
        return data
    st.session_state["last_good"] = data
    return data


def _live_tick(snap: Snapshot) -> list[live.Arrival]:
    """Что пришло из бота с прошлой проверки: всплывающие уведомления и строка «обновляется само»."""
    newest = live.last_id(snap)
    seen = st.session_state.get("seen_id")
    new = [] if seen is None or seen > newest else live.arrivals(snap, seen)  # seen > newest — базу пересоздали
    st.session_state["seen_id"] = newest
    for arrival in new[-live.MAX_TOASTS:]:
        st.toast(arrival.message, icon=RISK_ICON[arrival.signal["risk"]], duration="long")
    if len(new) > live.MAX_TOASTS:
        st.toast(f"И ещё {count(len(new) - live.MAX_TOASTS, SIGNAL_FORMS)} из бота.", icon="🆕")
    st.caption(f"🟢 Обновляется само каждые {live.REFRESH_SECONDS} сек · проверено в {datetime.now():%H:%M:%S} · "
               + heartbeat.status().label + (" · 🎬 демо-режим" if settings.demo_mode else ""))
    return new


def _plan_b() -> None:
    """DEMO_MODE, а бот не на связи: сценарное сообщение можно «переслать» прямо из панели.

    В базе и в отчёте такой сигнал подписан «имитация», студента за ним нет. Когда бот на связи, кнопок нет.
    """
    if not settings.demo_mode or heartbeat.status().state == "online":
        return
    scenarios = scenario.load_scenarios()
    with st.container(border=True):
        st.markdown("**🎬 План Б — у бота нет интернета.** Имитировать пересылку сценарного сообщения "
                    "(в базе и в отчёте будет подписано «имитация»):")
        for col, sc in zip(st.columns(len(scenarios)), scenarios):
            col.button(f"📨 №{sc.id} · {sc.button}", key=f"plan_b_{sc.id}", width="stretch",
                       on_click=_simulate, args=(sc.id,))


def _simulate(scenario_id: int) -> None:
    scenario.simulate(Database(), scenario_id)  # уведомление и подсветку сети покажет _live_tick, как для бота


def _where(s: dict) -> str:
    return s["channel"] or WHERE_RU.get(s["source"], "")


def _md(text: str) -> str:
    """Текст объявления или реплики показываем как есть, без markdown-разметки."""
    for ch in "\\`*_{}[]()#+-.!|>~<":
        text = text.replace(ch, "\\" + ch)
    return text.replace("\n", "  \n")


def _contacts_line(contacts: list[dict]) -> str:
    return ", ".join(pretty_contact(c["value"], c["kind"]) for c in contacts)


def _brand(snap: Snapshot) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    line = "**🛡️ QALQAN · Меч** — панель для полиции и банков"
    if any(s["source"] == "demo" for s in snap.signals):
        line += " &nbsp; :orange-badge[⚠️ в базе вымышленный демо-датасет: объявления, каналы и контакты придуманы]"
    st.markdown(line)


def _empty_state(db: Database) -> None:
    st.info("В базе пока нет сигналов. Загрузи вымышленный демо-датасет (80 объявлений, 4 сети) "
            "или перешли объявление боту-Щиту — оно появится здесь.")
    if st.button("📦 Загрузить демо-датасет", type="primary"):
        _load_demo(db)


def _load_demo(db: Database) -> None:
    risks = demo_load.load_into(db, demo_load.load_dataset())
    st.toast(f"Загружено {sum(risks.values())} вымышленных объявлений. Проверки из бота сохранены.", icon="📦")
    st.rerun()


# ---------------------------------------------------------------------------
# Выбор сети — общий для всех страниц (что выбрали на графе, то открыто в приманке и отчёте)
# ---------------------------------------------------------------------------
def _bump_graph() -> None:
    st.session_state["graph_nonce"] = st.session_state.get("graph_nonce", 0) + 1


def _picker_changed(key: str) -> None:
    st.session_state["cluster_no"] = st.session_state[key]
    _bump_graph()  # клик на графе сбрасываем — теперь выбор задаёт список


def cluster_picker(snap: Snapshot, key: str, *, allow_none: bool, label: str = "Сеть") -> int | None:
    options: list[int | None] = [c.number for c in snap.clusters]
    singles = snap.singles()
    if allow_none:
        options = [None, *options] + ([0] if singles else [])
    if not options:
        return None
    current = st.session_state.get("cluster_no")
    if current not in options:
        current = options[0]
    st.session_state[key] = current  # до создания виджета — так он всегда показывает общий выбор

    def fmt(n: int | None) -> str:
        if n is None:
            return NONE_LABEL
        if n == 0:
            return f"Не связаны с другими: {count(len(singles), ADS_FORMS)}"
        c = snap.cluster(n)
        return f"{c.caption} · {c.category_ru}"

    return st.selectbox(label, options, key=key, format_func=fmt, on_change=_picker_changed, args=(key,),
                        placeholder=NONE_LABEL)  # None Streamlit показывает как placeholder


def _on_graph_select(key: str) -> None:
    state = st.session_state.get(key) or {}
    picked = (state.get("selection") or {}).get(PICK) or []
    if isinstance(picked, dict):
        picked = [picked] if picked else []
    st.session_state["cluster_no"] = picked[0].get("cluster_no") if picked else None


def _go(page: str, number: int | None) -> None:
    st.session_state["cluster_no"] = number
    st.switch_page(PAGES[page])


# ---------------------------------------------------------------------------
# Страница 1. Сигналы
# ---------------------------------------------------------------------------
PERIODS = {"24h": ("сутки", timedelta(days=1)), "7d": ("неделя", timedelta(days=7)),
           "30d": ("месяц", timedelta(days=30)), "all": ("всё", None)}
SOURCE_FILTER = {"shield": live.LIVE_SOURCES, "demo": ("demo",)}  # «бот» — и сигналы Плана Б (они подписаны «имитация»)
WHEN = st.column_config.DatetimeColumn("Когда", format="DD.MM HH:mm", width=92)


def _matches(s: dict, query: str) -> bool:
    if not query:
        return True
    q = query.lower().strip()
    digits = "".join(ch for ch in q if ch.isdigit())
    if q in s["text"].lower():
        return True
    for c in s["contacts"]:
        if q in c["value"].lower() or (len(digits) >= 4 and digits in "".join(ch for ch in c["value"] if ch.isdigit())):
            return True
    return False


def page_signals() -> None:
    _, snap = _load_live()
    _brand(snap)
    st.subheader("📥 Сигналы")
    _signals_live()


@st.fragment(run_every=live.REFRESH_SECONDS)
def _signals_live() -> None:
    """Всё, что ниже заголовка, перечитывается из базы каждые 3 секунды."""
    db, snap = _load_live()
    _live_tick(snap)
    if not snap.signals:
        _empty_state(db)
        return
    _plan_b()
    fresh = live.fresh_ids(snap)

    f1, f2, f3, f4 = st.columns([3.1, 2.9, 1.8, 2.6])  # по ширине содержимого — чтобы ничего не обрезалось
    risks = f1.pills("Риск", ["high", "medium", "low"], selection_mode="multi", default=["high", "medium", "low"],
                     format_func=lambda r: f"{RISK_ICON[r]} {RISK_RU[r]}", key="f_risk")
    period = f2.segmented_control("Период", list(PERIODS), default="all", format_func=lambda p: PERIODS[p][0],
                                  key="f_period", required=True)
    source = f3.segmented_control("Источник", ["all", "shield", "demo"], default="all", key="f_source", required=True,
                                  format_func=lambda x: {"all": "все", "shield": "бот", "demo": "демо"}[x])
    query = f4.text_input("Поиск по тексту и контактам", placeholder="например, @demo_rabota или «карту»",
                          key="f_query")

    now = datetime.now(timezone.utc)
    since = now - PERIODS[period][1] if period and PERIODS[period][1] else None
    rows = [s for s in reversed(snap.signals)
            if (not risks or s["risk"] in risks)
            and (since is None or datetime.fromisoformat(s["created_at"]) >= since)
            and (source in (None, "all") or s["source"] in SOURCE_FILTER[source])
            and _matches(s, query)]

    in_nets = sum(bool(snap.cluster_of.get(s["id"])) for s in rows)
    last_day = sum(datetime.fromisoformat(s["created_at"]) >= now - timedelta(days=1) for s in rows)
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Сигналов", len(rows), delta=f"+{last_day} за сутки" if last_day else None, delta_color="off",
              border=True)
    m2.metric("🔴 Высокий риск", sum(s["risk"] == "high" for s in rows), border=True)
    m3.metric("В сетях", in_nets, help="Объявления, которые связаны с другими через общие контакты", border=True)
    m4.metric("Найдено сетей", len(snap.clusters), border=True,
              help="Группы объявлений с общими контактами — см. «Граф связей»")
    m5.metric("Студентов-датчиков", db.unique_students(), border=True,
              help="Сколько разных студентов проверили объявления через бота. В базе только хэш Telegram ID "
                   "с солью — сами ID, имена и username не хранятся.")

    if not rows:
        st.info("Под фильтры ничего не попало.")
        return

    table = pd.DataFrame([{
        "Когда": local_time(s["created_at"]).replace(tzinfo=None),
        "Источник": ("🆕 " if s["id"] in fresh else "") + SOURCE_RU.get(s["source"], s["source"]),
        "Риск": f"{RISK_ICON[s['risk']]} {RISK_RU[s['risk']]}",
        "Балл": s["score"],
        "Сеть": f"№{snap.cluster_of[s['id']]}" if snap.cluster_of.get(s["id"]) else "",
        "Схема": CATEGORY_RU.get(s["category"], s["category"]),
        "Текст": " ".join(s["text"].split()),
        "Контакты": _contacts_line(s["contacts"]),
        "Где": _where(s),
        "Анализ": ENGINE_RU.get(s["engine"], s["engine"]),
    } for s in rows])
    event = st.dataframe(
        # ключ меняется с приходом сигнала: выбор строки сбрасывается, а не «переезжает» на соседнюю
        table, hide_index=True, on_select="rerun", selection_mode="single-row", height=420,
        key=f"signals_table-{live.last_id(snap)}-{len(snap.signals)}",
        column_config={
            "Когда": WHEN,
            "Источник": st.column_config.TextColumn(width=118),
            "Балл": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d", width="small"),
            "Сеть": st.column_config.TextColumn(width="small"),
            "Текст": st.column_config.TextColumn(width="large"),
        },
    )
    st.caption("Выбери строку (кликни слева от неё), чтобы увидеть объявление целиком.")
    chosen = event.selection.rows if event and event.selection else []
    if chosen and chosen[0] < len(rows):
        _signal_details(snap, rows[chosen[0]])

    with st.expander("⚙️ Данные"):
        st.caption(f"База: {db.path}")
        if st.button("📦 Загрузить демо-датасет заново",
                     help="Даты объявлений станут «свежими». Проверки из бота сохранятся."):
            _load_demo(db)


def _signal_details(snap: Snapshot, s: dict) -> None:
    number = snap.cluster_of.get(s["id"])
    with st.container(border=True):
        st.markdown(f"**{RISK_ICON[s['risk']]} {RISK_RU[s['risk']].capitalize()} риск · {s['score']}/100 · "
                    f"{CATEGORY_RU.get(s['category'], s['category'])}** · {fmt_time(s['created_at'], True)} · "
                    f"{_md(_where(s))}")
        st.markdown("> " + _md(s["text"]))
        if s["signs"]:
            st.markdown("**Признаки:** " + "; ".join(_md(x) for x in s["signs"]))
        if s["contacts"]:
            st.markdown("**Контакты:** " + _md(_contacts_line(s["contacts"])))
        if number:
            cluster = snap.cluster(number)
            st.markdown(f"**Входит в сеть:** {cluster.caption}")
            b1, b2, b3 = st.columns(3)
            if b1.button("🕸️ Показать на графе", key="sig_graph"):
                _go("graph", number)
            if b2.button("🎣 ИИ-приманка", key="sig_bait"):
                _go("bait", number)
            if b3.button("📄 Отчёт по сети", key="sig_report"):
                _go("report", number)


# ---------------------------------------------------------------------------
# Страница 2. Граф связей
# ---------------------------------------------------------------------------
def page_graph() -> None:
    _, snap = _load_live()
    _brand(snap)
    st.subheader("🕸️ Граф связей")
    _graph_live()


def _chart(snap: Snapshot, selected: int | None, fresh: frozenset[int]):
    """График строится заново, только когда что-то изменилось (иначе — тот же, без лишней работы)."""
    key = (live.last_id(snap), len(snap.signals), selected, fresh)
    cached = st.session_state.get("graph_chart")
    if cached is None or cached[0] != key:
        cached = (key, graph_chart(snap, highlight=fresh, selected=selected)[0])
        st.session_state["graph_chart"] = cached
    return cached[1]


@st.fragment(run_every=live.REFRESH_SECONDS)
def _graph_live() -> None:
    """Граф и всё под ним перечитываются из базы каждые 3 секунды."""
    db, snap = _load_live()
    new = _live_tick(snap)
    if not snap.signals:
        _empty_state(db)
        return
    _plan_b()

    target = live.focus(new)
    if target is not None:  # новый сигнал прилип к сети — сразу показываем именно её
        st.session_state["cluster_no"] = target
        _bump_graph()
    selected = st.session_state.get("cluster_no")
    if selected not in (None, 0) and snap.cluster(selected) is None:
        selected = st.session_state["cluster_no"] = None
    chart = _chart(snap, selected, live.fresh_ids(snap))
    key = f"graph-{st.session_state.get('graph_nonce', 0)}"
    st.altair_chart(chart, key=key, on_select=partial(_on_graph_select, key), selection_mode=PICK, width="stretch")
    st.caption("● объявление · ◆ контакт (ник, телефон, ссылка) · линия — «в объявлении есть этот контакт». "
               "Серые — объявления, не связанные с другими. Кольцо и «новое» — сигнал из бота за последние "
               f"{int(live.NEW_WINDOW.total_seconds() // 60)} минут. **Кликни по сети** — ниже появится список её "
               "объявлений; двойной клик — сбросить выбор.")

    number = cluster_picker(snap, "graph_select", allow_none=True)
    if number is None:
        _networks_overview(snap)
    elif number == 0:
        singles = snap.singles()
        st.markdown(f"#### Не связаны с другими: {count(len(singles), ADS_FORMS)}")
        st.caption("У этих объявлений нет общих контактов с другими. Если появится объявление с тем же контактом, "
                   "они «слипнутся» в сеть.")
        _ads_table(singles)
    else:
        _cluster_details(snap, number)


def _networks_overview(snap: Snapshot) -> None:
    if not snap.clusters:
        st.info("Сетей пока нет: ни у каких двух подозрительных объявлений нет общих контактов.")
        return
    rows = []
    for c in snap.clusters:
        signals = snap.cluster_signals(c)
        last = max(s["created_at"] for s in signals)
        rows.append({"Сеть": f"№{c.number}", "Объявлений": len(signals), "Контактов": len(c.contact_ids),
                     "Схема": c.category_ru, "Контакты": _contacts_line(snap.cluster_contacts(c)),
                     "Последнее объявление": local_time(last).replace(tzinfo=None)})
    st.markdown("#### Найденные сети")
    st.dataframe(pd.DataFrame(rows), hide_index=True, column_config={
        "Последнее объявление": st.column_config.DatetimeColumn(format="DD.MM HH:mm")})


def _ads_table(signals: list[dict]) -> None:
    st.dataframe(pd.DataFrame([{
        "Когда": local_time(s["created_at"]).replace(tzinfo=None),
        "Риск": f"{RISK_ICON[s['risk']]} {RISK_RU[s['risk']]}",
        "Текст": " ".join(s["text"].split()),
        "Контакты": _contacts_line(s["contacts"]),
        "Где": s["channel"] or "переслано в бот",
    } for s in sorted(signals, key=lambda s: s["created_at"], reverse=True)]), hide_index=True, column_config={
        "Когда": WHEN,
        "Текст": st.column_config.TextColumn(width="large"),
    })


def _cluster_details(snap: Snapshot, number: int) -> None:
    cluster = snap.cluster(number)
    signals = snap.cluster_signals(cluster)
    contacts = snap.cluster_contacts(cluster)
    first, last = min(s["created_at"] for s in signals), max(s["created_at"] for s in signals)
    st.markdown(f"#### {cluster.caption}")
    st.markdown(f"**Схема:** {cluster.category_ru} · **период:** {fmt_time(first, True)} — {fmt_time(last, True)}")
    signs = top_signs(signals)
    if signs:
        st.markdown("**Чаще всего:** " + "; ".join(f"{label.lower()} ({n})" for label, n in signs))

    in_cluster = set(cluster.signal_ids)
    st.dataframe(pd.DataFrame([{
        "Контакт": pretty_contact(c["value"], c["kind"]),
        "Тип": KIND_RU.get(c["kind"], c["kind"]),
        "Объявлений": sum(i in in_cluster for i in c["signal_ids"]),
    } for c in contacts]), hide_index=True)
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("🎣 ИИ-приманка для этой сети", type="primary"):
        _go("bait", number)
    if b2.button("📄 Сформировать отчёт"):
        _go("report", number)
    st.markdown(f"**Объявления сети ({len(signals)})**")
    _ads_table(signals)


# ---------------------------------------------------------------------------
# Страница 3. ИИ-приманка (симуляция)
# ---------------------------------------------------------------------------
def _render_turn(container, turn: dict) -> None:
    with container.chat_message(turn["role"], avatar=AVATAR.get(turn["role"])):
        st.markdown(f"**{bait_sim.ROLE_RU.get(turn['role'], turn['role'])}:** {_md(turn['text'])}")


def _render_simulation(sim: bait_sim.Simulation) -> None:
    when = fmt_time(sim.created_at, True) if sim.created_at else ""
    note = f" — {sim.note}" if sim.note else ""
    st.caption(f"Симуляция от {when} · диалог: {sim.engine_ru}{note}. Реальным людям ничего не отправлялось.")
    for turn in sim.turns:
        _render_turn(st, turn)

    ev = sim.evidence or {}
    st.markdown("#### 🔎 Улики из диалога")
    st.info(ev.get("summary", ""))
    contacts = ev.get("contacts") or []
    if contacts:
        st.dataframe(pd.DataFrame([{
            "Контакт": pretty_contact(c["value"], c["kind"]),
            "Тип": KIND_RU.get(c["kind"], c["kind"]),
            "Новый": "🆕 новый" if c["new"] else "уже известен",
            "Реплика №": c["turn"],
        } for c in contacts]), hide_index=True)
    if ev.get("amounts"):
        st.markdown("**Суммы и проценты:** " + ", ".join(_md(a) for a in ev["amounts"]))


def page_bait() -> None:
    db, snap = load()
    _brand(snap)
    st.subheader("🎣 ИИ-приманка (симуляция)")
    st.markdown(SIM_BANNER, unsafe_allow_html=True)
    st.caption("Обе стороны диалога — ИИ: одна модель играет вербовщика по объявлениям выбранной сети, другая — "
               "студента-приманку, который выспрашивает подробности. Никаких реальных переписок: всё вымышлено.")
    if not snap.clusters:
        st.info("Сетей пока нет — сначала нужны сигналы (см. «Сигналы»).")
        return

    number = cluster_picker(snap, "bait_select", allow_none=False)
    cluster = snap.cluster(number)
    brief = bait_sim.brief_from_cluster(snap, cluster)
    with st.expander(f"Объявления сети, по которым играет «вербовщик» ({len(brief.ads)})"):
        for text in brief.ads:
            st.markdown("- " + _md(text))

    ai_ready = bool(settings.anthropic_api_key) and not llm.circuit_open()
    st.caption("ИИ подключён: диалог сгенерируется заново (около минуты)." if ai_ready else
               "ИИ недоступен (нет ключа или интернета) — будет показан заготовленный сценарий.")

    if st.button("▶ Запустить симуляцию", type="primary"):
        with st.status("Идёт симуляция…", expanded=True) as status:
            live = st.empty()
            box = live.container()
            sim = bait_sim.run_simulation(brief, on_turn=lambda turn: _render_turn(box, turn))
            if sim.engine != "llm":  # заготовка: показываем реплики по очереди, как живой диалог
                box = live.container()
                for turn in sim.turns:
                    _render_turn(box, turn)
                    time.sleep(SCRIPT_PAUSE)
            bait_sim.save(sim)
            status.update(label="Симуляция завершена", state="complete", expanded=False)

    sim = bait_sim.load(cluster.key)
    if sim is None:
        st.info("Нажми «Запустить симуляцию» — появится диалог и улики, которые из него удалось достать.")
        return
    _render_simulation(sim)


# ---------------------------------------------------------------------------
# Страница 4. Отчёт
# ---------------------------------------------------------------------------
def page_report() -> None:
    db, snap = load()
    _brand(snap)
    st.subheader("📄 Отчёт по сети")
    if not snap.clusters:
        st.info("Сетей пока нет — отчёт строится по сети (см. «Граф связей»).")
        return

    number = cluster_picker(snap, "report_select", allow_none=False)
    cluster = snap.cluster(number)
    sim = bait_sim.load(cluster.key)
    st.caption("В отчёт войдут: кратко о сети, граф связей, контакты, все объявления, "
               + ("ИИ-приманка (последняя симуляция), " if sim else "")
               + "выводы и правовая справка. Данных студентов в отчёте нет.")

    if st.button("📄 Сформировать отчёт", type="primary"):
        html = report.build_report(snap, cluster, simulation=sim)
        path = report.save_report(html, cluster)
        st.session_state["report"] = {"key": cluster.key, "html": html, "path": str(path)}

    rep = st.session_state.get("report")
    if not rep or rep["key"] != cluster.key:
        return
    path = Path(rep["path"])
    st.success(f"Отчёт сохранён: {path}")
    c1, c2, _ = st.columns([1, 1, 2])
    c1.download_button("⬇️ Скачать HTML", data=rep["html"].encode("utf-8"), file_name=path.name,
                       mime="text/html", width="stretch")
    if c2.button("🖨 Открыть в браузере (PDF)", width="stretch",
                 help="Откроется отдельной вкладкой. Там нажми «Сохранить в PDF» или Ctrl+P → «Сохранить как PDF»."):
        webbrowser.open(path.as_uri())
    st.caption("PDF: в открытом отчёте нажми «🖨 Сохранить в PDF / распечатать» → «Сохранить как PDF».")
    st.iframe(rep["html"], height=900)


# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(page_title="QALQAN · Меч", page_icon="🛡️", layout="wide")
    PAGES.update({
        "signals": st.Page(page_signals, title="Сигналы", icon="📥", default=True),  # главная, адрес «/»
        "graph": st.Page(page_graph, title="Граф связей", icon="🕸️", url_path="graph"),
        "bait": st.Page(page_bait, title="ИИ-приманка (симуляция)", icon="🎣", url_path="bait"),
        "report": st.Page(page_report, title="Отчёт", icon="📄", url_path="report"),
    })
    st.navigation(list(PAGES.values()), position="top").run()


if __name__ == "__main__":
    main()
