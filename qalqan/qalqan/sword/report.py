"""Отчёт по сети: один HTML-файл (без интернета и внешних файлов), который можно сразу распечатать в PDF.

Что внутри: кратко о сети, граф связей, контакты, все объявления, ИИ-приманка (если её запускали),
выводы и правовая справка из legal.yaml. Данных студентов в отчёте нет — только тексты объявлений и контакты.
Все данные экранируются: текст объявления не может «сломать» страницу или выполнить скрипт.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from qalqan import legal
from qalqan.config import PROJECT_ROOT
from qalqan.sword.bait_sim import ROLE_RU, Simulation
from qalqan.sword.graph import (ADS_FORMS, CONTACTS_FORMS, KIND_RU, RISK_ICON, RISK_RU, SOURCE_RU, Cluster,
                                Snapshot, cluster_svg, count, fmt_time, local_time, plural, pretty_contact,
                                top_signs)

REPORTS_DIR = PROJECT_ROOT / "reports"
LANG_RU = {"ru": "русский", "kk": "казахский"}

CSS = """
:root { --ink:#191919; --ink2:#666666; --line:#e7e7e7; --plane:#f9f9f9; --critical:#dc3c3d; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--plane); color: var(--ink);
       font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.page { max-width: 960px; margin: 0 auto; padding: 28px 36px 40px; background: #fff; }
.toolbar { max-width: 960px; margin: 0 auto; padding: 12px 36px; display: flex; gap: 14px; align-items: center;
           color: var(--ink2); }
.toolbar button { font: inherit; font-weight: 600; padding: 8px 16px; border-radius: 8px; border: 1px solid #c2c2c2;
                  background: #fff; cursor: pointer; }
.brand { font-weight: 700; letter-spacing: .08em; color: var(--ink2); font-size: 12px; text-transform: uppercase; }
h1 { font-size: 24px; margin: 4px 0 2px; }
h2 { font-size: 17px; margin: 28px 0 10px; padding-bottom: 4px; border-bottom: 1px solid var(--line); }
.meta { color: var(--ink2); margin: 0 0 12px; }
.banner { border: 2px solid var(--critical); color: var(--critical); font-weight: 700; padding: 8px 12px;
          border-radius: 8px; margin: 10px 0; }
.sim-banner { background: var(--critical); color: #fff; font-weight: 800; font-size: 16px; padding: 10px 14px;
              border-radius: 8px; letter-spacing: .02em; }
ul { margin: 6px 0; padding-left: 20px; }
li { margin: 3px 0; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; color: var(--ink2); font-weight: 600; border-bottom: 1px solid #c2c2c2; padding: 6px 8px; }
td { border-bottom: 1px solid var(--line); padding: 6px 8px; vertical-align: top; }
td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.muted { color: var(--ink2); }
figure { margin: 0; text-align: center; }
figcaption { color: var(--ink2); font-size: 12px; margin-top: 4px; }
.legend { display: inline-flex; gap: 18px; color: var(--ink2); font-size: 12px; }
.swatch { display: inline-block; width: 10px; height: 10px; border-radius: 50%; vertical-align: -1px;
          margin-right: 5px; }
.swatch.diamond { border-radius: 1px; transform: rotate(45deg); width: 9px; height: 9px; }
.chat { display: grid; gap: 8px; margin: 12px 0; }
.msg { max-width: 78%; padding: 8px 12px; border-radius: 10px; border: 1px solid var(--line); }
.msg .who { font-size: 11px; color: var(--ink2); font-weight: 600; }
.msg.recruiter { background: #fff4f4; border-color: #f3c9c9; }
.msg.bait { background: #f2f7fe; border-color: #c9dcf6; justify-self: end; }
.legal { background: var(--plane); border: 1px solid var(--line); border-radius: 8px; padding: 10px 14px; }
footer { margin-top: 28px; color: var(--ink2); font-size: 12px; border-top: 1px solid var(--line); padding-top: 10px; }
@media print {
  body { background: #fff; }
  .no-print { display: none !important; }
  .page { padding: 0; max-width: none; }
  h2 { break-after: avoid; }
  tr, .msg, figure { break-inside: avoid; }
  @page { size: A4; margin: 14mm 12mm; }
}
"""


def _e(value) -> str:
    return escape(str(value), quote=True)


def _period(signals: list[dict], dates_only: bool = False) -> tuple[str, str]:
    stamps = sorted(s["created_at"] for s in signals)
    if dates_only:
        return tuple(local_time(x).strftime("%d.%m.%Y") for x in (stamps[0], stamps[-1]))
    return fmt_time(stamps[0], with_year=True), fmt_time(stamps[-1], with_year=True)


def _channel(s: dict) -> str:
    if s.get("channel"):
        return s["channel"]
    if s["source"] == "shield":
        return "переслано студентом в бот"
    if s["source"] == "stage":
        return "имитация пересылки на показе (без интернета), не от студента"
    return SOURCE_RU.get(s["source"], s["source"])


def conclusions(snapshot: Snapshot, cluster: Cluster, simulation: Simulation | None = None,
                now: datetime | None = None) -> tuple[list[str], list[str]]:
    """Выводы и предлагаемые шаги — шаблонными фразами по данным сети (ИИ здесь не участвует)."""
    now = now or datetime.now(timezone.utc)
    signals = snapshot.cluster_signals(cluster)
    contacts = snapshot.cluster_contacts(cluster)
    first, last = _period(signals, dates_only=True)
    n_ads, n_contacts = len(signals), len(contacts)
    signs = top_signs(signals)

    found = [
        f"{count(n_ads, ADS_FORMS).capitalize()} за период с {first} по {last} связаны между собой через "
        f"{count(n_contacts, CONTACTS_FORMS)}: разные объявления ведут к одним и тем же людям. "
        f"Это признак одной сети, а не случайных совпадений.",
        f"Основная схема — {cluster.category_ru}."
        + (" Чаще всего в объявлениях: " + "; ".join(label[0].lower() + label[1:] for label, _ in signs) + "."
           if signs else ""),
    ]
    last_dt = max(datetime.fromisoformat(s["created_at"]) for s in signals)
    last_seen = fmt_time(last_dt.isoformat(), with_year=True)
    if now - last_dt <= timedelta(days=3):
        found.append(f"Последнее объявление появилось {last_seen} — сеть активна прямо сейчас.")
    else:
        found.append(f"Последняя активность — {last_seen}.")
    from_students = sum(s["source"] == "shield" for s in signals)
    if from_students:
        found.append(f"{count(from_students, ADS_FORMS).capitalize()} из этой сети студенты переслали в бот QALQAN — "
                     f"объявления сети доходят до студентов.")
    new_contacts = [pretty_contact(c["value"], c["kind"]) for c in (simulation.evidence.get("contacts", [])
                                                                    if simulation else []) if c.get("new")]
    if new_contacts:
        found.append("В симуляции ИИ-приманки вербовщик назвал новые контакты: " + ", ".join(new_contacts)
                     + ". Это вымышленные данные симуляции — они показывают, какие улики может дать приманка.")

    channels = sorted({s["channel"] for s in signals if s.get("channel")})
    steps = [
        "Проверить, кому принадлежат контакты сети: "
        + ", ".join(pretty_contact(c["value"], c["kind"]) for c in contacts) + ".",
        "Сообщить банкам о признаках схемы, чтобы они проверили связанные карты и счета.",
    ]
    if channels:
        steps.append("Предупредить студентов: объявления сети распространяются в каналах "
                     + ", ".join(f"«{c}»" for c in channels) + ".")
    return found, steps


def build_report(snapshot: Snapshot, cluster: Cluster, *, simulation: Simulation | None = None,
                 now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    signals = snapshot.cluster_signals(cluster)
    contacts = snapshot.cluster_contacts(cluster)
    texts = legal.report_texts()
    first, last = _period(signals)
    risks = Counter(s["risk"] for s in signals)
    langs = Counter(s["language"] for s in signals)
    mixed = sum(s["mixed"] for s in signals)
    sources = Counter(s["source"] for s in signals)
    is_demo = sources.get("demo", 0) > 0
    found, steps = conclusions(snapshot, cluster, simulation, now)
    generated = local_time(now.isoformat()).strftime("%d.%m.%Y %H:%M")

    in_cluster = set(cluster.signal_ids)
    rows_contacts = []
    for c in contacts:
        ids = [i for i in c["signal_ids"] if i in in_cluster]
        stamps = sorted(snapshot.by_id[i]["created_at"] for i in ids)
        rows_contacts.append(
            f"<tr><td class='nowrap'><b>{_e(pretty_contact(c['value'], c['kind']))}</b></td>"
            f"<td>{_e(KIND_RU.get(c['kind'], c['kind']))}</td><td class='num'>{len(ids)}</td>"
            f"<td class='num'>{_e(fmt_time(stamps[0], True))}</td><td class='num'>{_e(fmt_time(stamps[-1], True))}</td>"
            f"</tr>")

    rows_ads = []
    for i, s in enumerate(sorted(signals, key=lambda s: s["created_at"], reverse=True), start=1):
        own = ", ".join(pretty_contact(c["value"], c["kind"]) for c in s["contacts"])
        rows_ads.append(
            f"<tr><td class='num'>{i}</td><td class='num'>{_e(fmt_time(s['created_at'], True))}</td>"
            f"<td class='nowrap'>{RISK_ICON[s['risk']]} {_e(RISK_RU[s['risk']])}</td>"
            f"<td>{_e(_channel(s))}</td><td>{_e(s['text'])}</td><td class='nowrap'>{_e(own)}</td></tr>")

    risk_line = " · ".join(f"{RISK_ICON[r]} {RISK_RU[r]} — {risks[r]}" for r in ("high", "medium", "low") if risks[r])
    lang_line = ", ".join(f"{LANG_RU.get(lang, lang)} — {n}" for lang, n in langs.most_common())
    if mixed:
        lang_line += f" (из них вперемешку казахский и русский — {mixed})"
    source_line = ", ".join(f"{SOURCE_RU.get(src, src)} — {n}" for src, n in sources.most_common())
    signs = top_signs(signals)
    channels = Counter(_channel(s) for s in signals)

    parts = [
        "<!DOCTYPE html>",
        '<html lang="ru"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>QALQAN · {_e(cluster.caption)}</title>",
        f"<style>{CSS}</style></head><body>",
        '<div class="toolbar no-print"><button type="button" onclick="window.print()">'
        "🖨 Сохранить в PDF / распечатать</button>"
        "<span>В окне печати выбери «Сохранить как PDF».</span></div>",
        '<main class="page">',
        '<div class="brand">QALQAN · Меч · аналитическая справка</div>',
        f"<h1>{_e(cluster.caption)}</h1>",
        f'<p class="meta">{_e(cluster.category_ru.capitalize())} · сформировано {_e(generated)}</p>',
    ]
    if is_demo:
        parts.append('<div class="banner">ПРОТОТИП. Объявления, каналы и контакты демо-датасета вымышлены.</div>')

    parts += [
        "<h2>Кратко</h2><ul>",
        f"<li><b>Период:</b> с {_e(first)} по {_e(last)}</li>",
        f"<li><b>Объявлений:</b> {len(signals)}; <b>контактов:</b> {len(contacts)}</li>",
        f"<li><b>Риск:</b> {_e(risk_line)}</li>",
        f"<li><b>Языки:</b> {_e(lang_line)}</li>",
        f"<li><b>Откуда сигналы:</b> {_e(source_line)}</li>",
        "<li><b>Где замечены:</b> " + _e(", ".join(f"{ch} ({n})" for ch, n in channels.most_common())) + "</li>",
    ]
    if signs:
        parts.append("<li><b>Главные признаки:</b><ul>"
                     + "".join(f"<li>{_e(label)} — в {n} {plural(n, ('объявлении', 'объявлениях', 'объявлениях'))}</li>"
                               for label, n in signs) + "</ul></li>")
    parts.append("</ul>")

    parts += [
        "<h2>Граф связей</h2><figure>",
        cluster_svg(snapshot, cluster),
        f'<figcaption><span class="legend"><span><span class="swatch" style="background:{_e(cluster.color)}">'
        f'</span>объявление</span><span><span class="swatch diamond" style="background:{_e(cluster.color)}">'
        "</span>контакт (ник, телефон, ссылка)</span><span>линия — «в объявлении есть этот контакт»</span>"
        "</span></figcaption></figure>",
        "<h2>Контакты сети</h2><table><thead><tr><th>Контакт</th><th>Тип</th><th>Объявлений</th>"
        "<th>Впервые</th><th>Последний раз</th></tr></thead><tbody>",
        *rows_contacts,
        "</tbody></table>",
        f"<h2>Объявления ({len(signals)})</h2><table><thead><tr><th>№</th><th>Когда</th><th>Риск</th>"
        "<th>Где</th><th>Текст</th><th>Контакты</th></tr></thead><tbody>",
        *rows_ads,
        "</tbody></table>",
    ]

    if simulation and simulation.turns:
        parts += [
            "<h2>ИИ-приманка</h2>",
            '<div class="sim-banner">СИМУЛЯЦИЯ. В реальности — только по согласованию с полицией.</div>',
            f'<p class="muted">Диалог: {_e(simulation.engine_ru)}'
            + (f" ({_e(simulation.note)})" if simulation.note else "")
            + f" · {_e(fmt_time(simulation.created_at, True)) if simulation.created_at else ''}. "
            "Реальным людям ничего не отправлялось.</p>",
            '<div class="chat">',
            *(f'<div class="msg {_e(t["role"])}"><div class="who">{_e(ROLE_RU.get(t["role"], t["role"]))}</div>'
              f'{_e(t["text"])}</div>' for t in simulation.turns),
            "</div>",
            f"<p><b>Улики из диалога:</b> {_e(simulation.evidence.get('summary', ''))}</p>",
        ]

    parts += [
        "<h2>Выводы</h2><ul>", *(f"<li>{_e(x)}</li>" for x in found), "</ul>",
        "<h2>Предлагаемые шаги</h2><ul>", *(f"<li>{_e(x)}</li>" for x in steps), "</ul>",
        "<h2>Правовая справка</h2>",
        f'<div class="legal">{_e(texts["legal_ru"])}</div>',
        f"<footer>{_e(texts['disclaimer_ru'])}<br>Сформировано автоматически: QALQAN · Меч, {_e(generated)}.</footer>",
        "</main></body></html>",
    ]
    return "\n".join(parts)


def save_report(html: str, cluster: Cluster, *, directory: Path | None = None, now: datetime | None = None) -> Path:
    """Сохранить отчёт в папку reports/ (её нет в git). Возвращает путь к файлу."""
    directory = Path(directory or REPORTS_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = local_time((now or datetime.now(timezone.utc)).isoformat()).strftime("%Y%m%d-%H%M%S")
    path = directory / f"qalqan_set-{cluster.number}_{stamp}.html"
    path.write_text(html, encoding="utf-8")
    return path
