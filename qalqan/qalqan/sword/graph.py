"""Граф связей Меча: объявления ↔ контакты, сети (кластеры), раскладка и картинки.

Узлы — объявления (сигналы) и контакты; ребро = «в объявлении есть этот контакт».
Сеть (кластер) — связная группа, в которой не меньше двух объявлений и хотя бы одно подозрительное:
значит, разные объявления ведут к одним и тем же людям.

Раскладка без случайностей и «устойчивая»: каждое новое объявление занимает следующее свободное место
рядом со своим контактом, а старые узлы не двигаются. Поэтому на сцене видно, как новый сигнал
«прилипает» к своей сети, а не как весь граф перетряхивается.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html import escape

import altair as alt
import networkx as nx
import pandas as pd

from qalqan.analyzer.rules import find_signals

# ---------------------------------------------------------------------------
# Подписи и цвета
# ---------------------------------------------------------------------------
CATEGORY_RU = {
    "drop_recruitment": "вербовка дропперов",
    "phishing": "фишинг",
    "fake_job": "фейковые вакансии",
    "other": "подозрительные объявления",
    "safe": "без признаков",
}
RISK_RU = {"high": "высокий", "medium": "средний", "low": "низкий"}
RISK_ICON = {"high": "🔴", "medium": "🟡", "low": "🟢"}
KIND_RU = {"telegram": "Telegram", "phone": "телефон", "link": "ссылка", "email": "e-mail"}
SOURCE_RU = {"shield": "Щит (бот)", "demo": "демо-датасет", "stage": "имитация"}
# Откуда сигнал, если у него нет канала. stage — «План Б» на показе: пересылка сымитирована в панели без интернета
WHERE_RU = {"shield": "переслано в бот", "stage": "План Б: имитация пересылки, у бота нет интернета"}

# Цвета сетей — в фиксированном порядке (проверены на различимость, в том числе при дальтонизме).
PALETTE = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
OTHER_COLOR = "#8c8c8c"   # сети после восьмой — серые: больше 8 цветов глаз всё равно не различит
SINGLE_COLOR = "#b5b5b5"  # объявления, не связанные с другими
EDGE_COLOR = "#c9c9c9"
INK = "#191919"
INK_2 = "#666666"

ADS_FORMS = ("объявление", "объявления", "объявлений")
CONTACTS_FORMS = ("контакт", "контакта", "контактов")


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """Русское окончание после числа: 1 объявление, 2 объявления, 5 объявлений, 21 объявление."""
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return forms[1]
    return forms[2]


def count(n: int, forms: tuple[str, str, str]) -> str:
    return f"{n} {plural(n, forms)}"


def local_time(iso: str) -> datetime:
    """Время из базы (UTC) → местное время компьютера, на котором запущена панель."""
    return datetime.fromisoformat(iso).astimezone()


def fmt_time(iso: str, with_year: bool = False) -> str:
    return local_time(iso).strftime("%d.%m.%Y %H:%M" if with_year else "%d.%m %H:%M")


def short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def pretty_contact(value: str, kind: str = "") -> str:
    """Контакт для глаз: телефон «+70000000011» → «+7 000 000 00 11», остальное как есть."""
    if (kind in ("", "phone")) and len(value) == 12 and value.startswith("+7") and value[1:].isdigit():
        return f"{value[:2]} {value[2:5]} {value[5:8]} {value[8:10]} {value[10:]}"
    return value


# ---------------------------------------------------------------------------
# Сети (кластеры)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Cluster:
    number: int                    # «Сеть №1» — по порядку появления сетей: новая сеть получает следующий номер
    key: str                       # постоянный ключ по набору контактов (для сохранённых симуляций)
    signal_ids: tuple[int, ...]
    contact_ids: tuple[int, ...]
    category: str                  # главная схема: drop_recruitment / phishing / fake_job / other
    color: str
    formed_at: int = 0             # id объявления, с которым группа стала сетью

    @property
    def caption(self) -> str:
        """Подпись словами: «Сеть №1: 14 объявлений, 3 контакта»."""
        return (f"Сеть №{self.number}: {count(len(self.signal_ids), ADS_FORMS)}, "
                f"{count(len(self.contact_ids), CONTACTS_FORMS)}")

    @property
    def category_ru(self) -> str:
        return CATEGORY_RU.get(self.category, self.category)


@dataclass
class Snapshot:
    """Всё, что панель знает о базе в данный момент: сигналы, контакты и найденные сети."""

    signals: list[dict]
    by_id: dict[int, dict]
    contacts: dict[int, dict]               # id → {"id", "kind", "value", "signal_ids"}
    clusters: list[Cluster]
    cluster_of: dict[int, int] = field(default_factory=dict)  # id сигнала → номер сети (0 — не в сети)

    def cluster(self, number: int | None) -> Cluster | None:
        return next((c for c in self.clusters if c.number == number), None)

    def cluster_signals(self, cluster: Cluster) -> list[dict]:
        return [self.by_id[i] for i in cluster.signal_ids]

    def cluster_contacts(self, cluster: Cluster) -> list[dict]:
        return [self.contacts[i] for i in cluster.contact_ids]

    def singles(self) -> list[dict]:
        return [s for s in self.signals if not self.cluster_of.get(s["id"])]


def cluster_key(contacts: list[dict]) -> str:
    raw = "\n".join(sorted(f"{c['kind']}:{c['value']}" for c in contacts))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


_CATEGORY_PRIORITY = {"drop_recruitment": 0, "phishing": 1, "fake_job": 2, "other": 3, "safe": 4}


def _main_category(signals: list[dict]) -> str:
    risky = [s["category"] for s in signals if s["risk"] != "low" and s["category"] != "safe"] or ["other"]
    counts = Counter(risky)
    return min(counts, key=lambda c: (-counts[c], _CATEGORY_PRIORITY.get(c, 9)))


def _is_network(signals: list[dict]) -> bool:
    return len(signals) >= 2 and any(s["risk"] != "low" for s in signals)


def _formed_at(signal_ids: list[int], by_id: dict[int, dict]) -> int:
    """id объявления, с которым группа впервые стала сетью (≥ 2 связанных объявлений, есть подозрительные).

    Нумеруем сети по этому моменту: тогда новая сеть всегда получает следующий номер, а у старых номера
    и цвета не меняются — даже если новое объявление связало два старых одиночных.
    """
    parent: dict[int, int] = {}
    members: dict[int, list[dict]] = {}
    owner: dict[int, int] = {}  # контакт → объявление, где он встретился первым

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for sid in signal_ids:  # по порядку появления
        parent[sid], members[sid] = sid, [by_id[sid]]
        for c in by_id[sid]["contacts"]:
            other = owner.setdefault(c["id"], sid)
            a, b = find(sid), find(other)
            if a != b:
                parent[b] = a
                members[a] += members.pop(b)
        if _is_network(members[find(sid)]):
            return sid
    return signal_ids[-1]


def build_snapshot(signals: list[dict]) -> Snapshot:
    """Найти сети: связные группы графа «объявление — контакт», где ≥ 2 объявлений и есть подозрительные."""
    signals = sorted(signals, key=lambda s: s["id"])
    by_id = {s["id"]: s for s in signals}
    contacts: dict[int, dict] = {}
    g = nx.Graph()
    for s in signals:
        g.add_node(("s", s["id"]))
        for c in s["contacts"]:
            item = contacts.setdefault(c["id"], {"id": c["id"], "kind": c["kind"], "value": c["value"],
                                                  "signal_ids": []})
            item["signal_ids"].append(s["id"])
            g.add_edge(("s", s["id"]), ("c", c["id"]))

    groups = []
    for component in nx.connected_components(g):
        signal_ids = sorted(n[1] for n in component if n[0] == "s")
        contact_ids = sorted(n[1] for n in component if n[0] == "c")
        if _is_network([by_id[i] for i in signal_ids]):
            groups.append((_formed_at(signal_ids, by_id), signal_ids, contact_ids))
    groups.sort(key=lambda grp: (grp[0], grp[1][0]))  # раньше стала сетью — меньше номер

    clusters, cluster_of = [], {}
    for number, (formed_at, signal_ids, contact_ids) in enumerate(groups, start=1):
        cluster = Cluster(
            number=number,
            key=cluster_key([contacts[i] for i in contact_ids]),
            signal_ids=tuple(signal_ids),
            contact_ids=tuple(contact_ids),
            category=_main_category([by_id[i] for i in signal_ids]),
            color=PALETTE[number - 1] if number <= len(PALETTE) else OTHER_COLOR,
            formed_at=formed_at,
        )
        clusters.append(cluster)
        cluster_of.update({i: number for i in signal_ids})
    return Snapshot(signals=signals, by_id=by_id, contacts=contacts, clusters=clusters, cluster_of=cluster_of)


def top_signs(signals: list[dict], n: int = 3) -> list[tuple[str, int]]:
    """Самые частые признаки в объявлениях сети — по-русски, одинаково для текстов на kk и ru."""
    counts: Counter = Counter()
    weights: dict[str, int] = {}
    for s in signals:
        for sig in find_signals(s["text"]):
            counts[sig.label_ru] += 1
            weights[sig.label_ru] = sig.weight
    ranked = sorted(counts, key=lambda label: (-counts[label], -weights[label], label))
    return [(label, counts[label]) for label in ranked[:n]]


# ---------------------------------------------------------------------------
# Раскладка одной сети: контакты — «узлы-центры», объявления — веером вокруг своего контакта
# ---------------------------------------------------------------------------
HUB_R = 80        # на таком расстоянии от центра сети стоят её контакты
AD_R0 = 46        # первый ряд объявлений вокруг контакта
RING_GAP = 22     # каждый следующий ряд — дальше на столько
AD_GAP = 21       # расстояние между соседними объявлениями
FAN = math.radians(80)   # веер объявлений: ±80° от направления «наружу»
SHARED_OUT = 38   # объявления с двумя контактами — между ними, чуть наружу
MIN_DIST = 15     # ближе этого узлы не ставим — сдвигаем новый


def _vdc(k: int) -> float:
    """Последовательность ван дер Корпута: 0, ½, ¼, ¾, ⅛ … — места по кругу заполняются равномерно."""
    result, denom = 0.0, 1.0
    while k:
        denom *= 2
        k, rem = divmod(k, 2)
        result += rem / denom
    return result


def _hubs(n: int) -> list[tuple[float, float, float]]:
    """Где стоят контакты сети: (x, y, угол «наружу»). Ось y направлена вниз, как на экране."""
    if n == 1:
        return [(0.0, 0.0, -math.pi / 2)]
    if n == 2:
        return [(-HUB_R, 0.0, math.pi), (HUB_R, 0.0, 0.0)]
    r = max(HUB_R, n * 24)
    angles = [-math.pi / 2 + 2 * math.pi * k / n for k in range(n)]
    return [(r * math.cos(a), r * math.sin(a), a) for a in angles]


def _fan_slot(i: int, n_hubs: int) -> tuple[float, float]:
    """i-е место вокруг контакта: (радиус, угол относительно направления «наружу»)."""
    ring, k = 0, i
    while True:
        r = AD_R0 + ring * RING_GAP
        if n_hubs == 1:  # один контакт — объявления по всему кругу
            capacity = max(1, int(2 * math.pi * r // AD_GAP))
            if k < capacity:
                return r, 2 * math.pi * _vdc(k)
        else:
            step = AD_GAP / r
            half = int(FAN // step)
            if ring % 2 == 0:
                offsets = [0.0] + [sign * j for j in range(1, half + 1) for sign in (1, -1)]
            else:  # нечётные ряды — со сдвигом на полшага, чтобы узлы не стояли друг за другом
                offsets = [sign * (j - 0.5) for j in range(1, half + 1) for sign in (1, -1)]
            if k < len(offsets):
                return r, offsets[k] * step
            k -= len(offsets)
            ring += 1
            continue
        k -= capacity
        ring += 1


def _free(x: float, y: float, placed: list[tuple[float, float]]) -> bool:
    return all((x - px) ** 2 + (y - py) ** 2 >= MIN_DIST ** 2 for px, py in placed)


MAX_HUB_LABEL = 24       # длинные контакты на графе сокращаем (полностью — во всплывающей подсказке)
LABEL_CHAR_W = 6.0       # примерная ширина буквы подписи (шрифт 10.5 px)


def hub_label(contact: dict) -> str:
    return short(pretty_contact(contact["value"], contact["kind"]), MAX_HUB_LABEL)


def _label_dy(hub_y: float, n_hubs: int) -> float:
    """Подпись контакта: у верхнего — снизу, у остальных — сверху (со стороны центра сети)."""
    if n_hubs == 1 or hub_y < -1:
        return 18.0
    return -18.0


def _label_box(hx: float, hy: float, text: str, n_hubs: int) -> tuple[float, float, float, float]:
    cy = hy + _label_dy(hy, n_hubs)
    half = (LABEL_CHAR_W * len(text) + 6) / 2
    return hx - half, cy - 8, hx + half, cy + 8


def _hits_label(x: float, y: float, boxes: list[tuple[float, float, float, float]], r: float = 8.0) -> bool:
    for x0, y0, x1, y1 in boxes:
        nx_, ny_ = min(max(x, x0), x1), min(max(y, y0), y1)
        if (x - nx_) ** 2 + (y - ny_) ** 2 < r * r:
            return True
    return False


def layout_cluster(snapshot: Snapshot, cluster: Cluster) -> dict:
    """Координаты одной сети вокруг точки (0, 0).

    Возвращает {"contacts": {id: (x, y, угол)}, "ads": {id: (x, y)}, "labels": {id: (x, y, текст)}}.
    Объявления не ставятся на подписи контактов; i-е объявление у контакта всегда занимает i-е свободное место,
    поэтому новые объявления не сдвигают старые.
    """
    n = len(cluster.contact_ids)
    hubs = dict(zip(cluster.contact_ids, _hubs(n)))
    labels, boxes = {}, []
    for contact_id, (hx, hy, _) in hubs.items():
        text = hub_label(snapshot.contacts[contact_id])
        labels[contact_id] = (hx, hy + _label_dy(hy, n), text)
        boxes.append(_label_box(hx, hy, text, n))
    placed = [(x, y) for x, y, _ in hubs.values()]
    used: Counter = Counter()
    ads: dict[int, tuple[float, float]] = {}

    def fan_position(hub_id: int, index: int) -> tuple[float, float, float, float]:
        """index-е место веера, которое не попадает на подписи: (x, y, направление x, направление y)."""
        hx, hy, angle = hubs[hub_id]
        free, j = -1, 0
        while True:
            r, offset = _fan_slot(j, n)
            a = angle + offset
            x, y = hx + r * math.cos(a), hy + r * math.sin(a)
            if not _hits_label(x, y, boxes):
                free += 1
                if free == index:
                    return x, y, math.cos(a), math.sin(a)
            j += 1

    for signal_id in cluster.signal_ids:  # по порядку id: новое объявление не сдвигает старые
        own = tuple(sorted(c["id"] for c in snapshot.by_id[signal_id]["contacts"] if c["id"] in hubs))
        slot = used[own]
        used[own] += 1
        if len(own) == 1:
            x, y, ux, uy = fan_position(own[0], slot)
        else:
            ax = sum(hubs[i][0] for i in own) / len(own)
            ay = sum(hubs[i][1] for i in own) / len(own)
            dist = math.hypot(ax, ay)
            if dist > 8:  # между контактами, чуть наружу от центра сети
                ux, uy = ax / dist, ay / dist
                bx, by = ax + ux * SHARED_OUT, ay + uy * SHARED_OUT
                sx, sy = -uy, ux
            else:  # контакты друг напротив друга — объявления в центре, столбиком
                (x1, y1, _), (x2, y2, _) = hubs[own[0]], hubs[own[1]]
                norm = math.hypot(x2 - x1, y2 - y1) or 1.0
                ux, uy = -(y2 - y1) / norm, (x2 - x1) / norm
                bx, by, sx, sy = ax, ay, ux, uy
            t = (slot + 1) // 2 * (1 if slot % 2 else -1)  # 0, +1, -1, +2, -2 …
            x, y = bx + sx * t * AD_GAP, by + sy * t * AD_GAP
        for _ in range(12):  # на всякий случай: не ставим узел на узел или на подпись
            if _free(x, y, placed) and not _hits_label(x, y, boxes):
                break
            x, y = x + ux * 12, y + uy * 12
        placed.append((x, y))
        ads[signal_id] = (x, y)
    return {"contacts": hubs, "ads": ads, "labels": labels}


# ---------------------------------------------------------------------------
# Раскладка всего графа: сети в сетке, одиночные объявления — полосой внизу
# ---------------------------------------------------------------------------
CELL_W, CELL_H = 290, 270   # клетка одной сети (без подписи)
CAPTION_H = 46              # место под подпись над сетью
NODE_R = 9                  # радиус узла с запасом
ITEM_W = 22                 # ширина одного одиночного объявления в полосе
TARGET_ASPECT = 2.6         # примерная форма области графа (ширина / высота) на ноутбуке и проекторе
ANCHOR_DY = 20              # веер над верхним контактом выше, чем под нижними, — центр сети чуть ниже середины


@dataclass
class GraphLayout:
    nodes: list[dict]
    edges: list[dict]
    captions: list[dict]
    hub_labels: list[dict]
    strip: dict | None
    width: float
    height: float
    cell_w: float = CELL_W


def _strip_items(snapshot: Snapshot) -> list[list[dict]]:
    """Одиночные объявления, сгруппированные по общим контактам (обычно — по одному)."""
    singles = snapshot.singles()
    g = nx.Graph()
    for s in singles:
        g.add_node(("s", s["id"]))
        for c in s["contacts"]:
            g.add_edge(("s", s["id"]), ("c", c["id"]))
    items = []
    for component in nx.connected_components(g):
        ids = sorted(n[1] for n in component if n[0] == "s")
        if ids:
            items.append([snapshot.by_id[i] for i in ids])
    items.sort(key=lambda item: item[0]["id"])
    return items


def _item_width(item: list[dict]) -> int:
    contacts = {c["id"] for s in item for c in s["contacts"]}
    return max(len(item), len(contacts), 1)


def _strip_slots(items: list[list[dict]], per_row: int) -> tuple[list[tuple[int, int]], int]:
    """(ряд, место в ряду) для каждой группы одиночных объявлений и сколько всего рядов.
    Группа не разрывается между рядами; новые объявления встают в конец — старые не сдвигаются."""
    slot, positions = 0, []
    for item in items:
        w = min(_item_width(item), per_row)
        if slot % per_row + w > per_row:
            slot += per_row - slot % per_row
        positions.append(divmod(slot, per_row))
        slot += w
    return positions, (math.ceil(slot / per_row) if items else 0)


def layout_graph(snapshot: Snapshot, highlight: frozenset[int] | set[int] = frozenset(),
                 selected: int | None = None) -> GraphLayout:
    """Раскладка всего графа. selected — выбранная сеть (остальные бледнее; 0 — одиночные объявления)."""
    cluster_layouts = [(c, layout_cluster(snapshot, c)) for c in snapshot.clusters]

    # Размер клетки: стандартный, если какая-то сеть не влезает — больше.
    # Центр сети (середина между её контактами) всегда в одной точке клетки: когда в сеть добавляется
    # объявление, старые узлы не сдвигаются — новое просто появляется рядом.
    cell_w, cell_h = CELL_W, CELL_H
    for c, lay in cluster_layouts:
        pts = [(x, y) for x, y, _ in lay["contacts"].values()] + list(lay["ads"].values())
        x0, x1 = min(p[0] for p in pts) - NODE_R, max(p[0] for p in pts) + NODE_R
        y0, y1 = min(p[1] for p in pts) - NODE_R, max(p[1] for p in pts) + NODE_R
        cell_w = max(cell_w, 2 * max(-x0, x1) + 24)
        cell_h = max(cell_h, 2 * max(-(y0 + ANCHOR_DY), y1 + ANCHOR_DY) + 24)
    row_h = cell_h + CAPTION_H

    items = _strip_items(snapshot)
    n = len(cluster_layouts)

    def strip_height(total_w: float) -> float:
        if not items:
            return 0.0
        return 34 + _strip_slots(items, max(1, int((total_w - 24) // ITEM_W)))[1] * 46

    if n:
        best = None
        for cols in range(1, n + 1):
            rows = math.ceil(n / cols)
            w = cols * cell_w
            h = rows * row_h + strip_height(w)
            scale = min(TARGET_ASPECT / w, 1 / h)  # во сколько раз влезет в область 2.6 : 1
            if best is None or scale > best[0] + 1e-12:
                best = (scale, cols)
        cols = best[1]
        width = cols * cell_w
    else:
        cols, width = 1, max(CELL_W * 2, 24 + ITEM_W * min(len(items), 40))
    rows = math.ceil(n / cols) if n else 0

    nodes, edges, captions, hub_labels = [], [], [], []

    def ad_node(s: dict, x: float, y: float, number: int, color: str) -> dict:
        risk = s["risk"]
        title = f"Объявление · {fmt_time(s['created_at'])} · {RISK_ICON[risk]} {RISK_RU[risk]} риск"
        return {"id": f"s{s['id']}", "kind": "ad", "shape": "circle", "x": x, "y": y, "cluster_no": number,
                "color": color, "size": 170 if s["id"] in highlight else 115, "new": s["id"] in highlight,
                "title": title, "info": short(s["text"], 110)}

    def contact_node(c: dict, x: float, y: float, number: int, color: str) -> dict:
        k = len(c["signal_ids"])
        return {"id": f"c{c['id']}", "kind": "contact", "shape": "diamond", "x": x, "y": y, "cluster_no": number,
                "color": color, "size": 250, "new": False, "title": f"Контакт · {KIND_RU.get(c['kind'], c['kind'])}",
                "info": f"{pretty_contact(c['value'], c['kind'])} — в {k} "
                        f"{plural(k, ('объявлении', 'объявлениях', 'объявлениях'))}"}

    for idx, (c, lay) in enumerate(cluster_layouts):
        row, col = divmod(idx, cols)
        cx = col * cell_w + cell_w / 2
        cy = row * row_h + CAPTION_H + cell_h / 2 + ANCHOR_DY
        left, top = col * cell_w + 14, row * row_h
        # число объявлений — в заголовке (оно растёт на показе), контакты — второй строкой: на узком экране
        # (половина экрана рядом с Telegram) обрезается вторая строка, а не главное число
        captions.append({"x": left + 16, "y": top + 16, "dot_x": left + 5,
                         "text": f"Сеть №{c.number}: {count(len(c.signal_ids), ADS_FORMS)}",
                         "sub": f"{count(len(c.contact_ids), CONTACTS_FORMS)} · {c.category_ru}",
                         "color": c.color, "cluster_no": c.number})
        for contact_id, (hx, hy, angle) in lay["contacts"].items():
            contact = snapshot.contacts[contact_id]
            nodes.append(contact_node(contact, cx + hx, cy + hy, c.number, c.color))
            lx, ly, text = lay["labels"][contact_id]  # подпись — со стороны центра сети
            hub_labels.append({"x": cx + lx, "y": cy + ly, "text": text, "cluster_no": c.number})
        for signal_id, (ax, ay) in lay["ads"].items():
            s = snapshot.by_id[signal_id]
            nodes.append(ad_node(s, cx + ax, cy + ay, c.number, c.color))
            for contact in s["contacts"]:
                if contact["id"] in lay["contacts"]:
                    hx, hy, _ = lay["contacts"][contact["id"]]
                    edges.append({"x": cx + ax, "y": cy + ay, "x2": cx + hx, "y2": cy + hy, "cluster_no": c.number})

    strip = None
    if items:
        top = rows * row_h + (8 if rows else 0)
        per_row = max(1, int((width - 24) // ITEM_W))
        suspicious = sum(s["risk"] != "low" for item in items for s in item)
        total = sum(len(item) for item in items)
        strip = {"x": 12, "y": top + 12, "cluster_no": 0,
                 "text": f"Не связаны с другими: {count(total, ADS_FORMS)}, из них подозрительных — {suspicious}"}
        positions, _ = _strip_slots(items, per_row)
        for item, (r, col_slot) in zip(items, positions):
            base_x = 24 + col_slot * ITEM_W
            y_ad = top + 34 + r * 46 + 6
            contact_xy: dict[int, tuple[float, float]] = {}
            for j, s in enumerate(item):
                x = base_x + j * ITEM_W
                nodes.append(ad_node(s, x, y_ad, 0, SINGLE_COLOR))
                for contact in s["contacts"]:
                    if contact["id"] not in contact_xy:
                        k = len(contact_xy)
                        contact_xy[contact["id"]] = (base_x + k * ITEM_W, y_ad + 20)
                        nodes.append(contact_node(snapshot.contacts[contact["id"]], *contact_xy[contact["id"]], 0,
                                                  SINGLE_COLOR))
                    cx2, cy2 = contact_xy[contact["id"]]
                    edges.append({"x": x, "y": y_ad, "x2": cx2, "y2": cy2, "cluster_no": 0})
        height = top + strip_height(width) + 8
    else:
        height = rows * row_h + 8

    for node in nodes:  # округляем: данные графика компактнее, а точность в сотых пикселя не нужна
        node["x"], node["y"] = round(node["x"], 2), round(node["y"], 2)
    for item in (*nodes, *edges, *captions, *hub_labels):  # выбранная сеть яркая, остальные бледнее
        item["dim"] = selected is not None and item["cluster_no"] != selected
    return GraphLayout(nodes=nodes, edges=edges, captions=captions, hub_labels=hub_labels, strip=strip,
                       width=float(width), height=float(max(height, 120)), cell_w=float(cell_w))


# ---------------------------------------------------------------------------
# Картинка для панели (Altair / Vega-Lite): работает без интернета, клик выбирает сеть
# ---------------------------------------------------------------------------
PICK = "pick"  # имя выбора в графе: панель читает event.selection["pick"]

# Ширина клетки одной сети на экране, px: половина экрана Mac 15" (≈720 px) — клетка ≈170 px,
# половина проектора 1280 — ≈150, половина 1920 — ≈200. Уже этой ширины подписи контактов налезают
# друг на друга — их не видно (контакт — при наведении и в отчёте)
HUB_LABELS_MIN_PX = 225
CAPTION_DX = 11  # заголовок сети — на столько px правее центра кружка: кружок одного размера при любом масштабе


def graph_chart(snapshot: Snapshot, *, highlight: frozenset[int] | set[int] = frozenset(),
                selected: int | None = None, height: int | None = None) -> tuple[alt.LayerChart, int]:
    """График сетей и подходящая высота в пикселях. Масштаб по x и y одинаковый при любой ширине экрана.

    Выбрать сеть можно кликом (выбор «pick» внутри графика) или снаружи — параметром selected.
    """
    lay = layout_graph(snapshot, highlight, selected)
    w, h = lay.width, lay.height
    height = height or int(min(max(h * 1.1, 300), 760))

    # «Вписать с сохранением пропорций»: одна и та же единица = одинаковое число пикселей по x и y
    k = f"min(max(width, 1) / {w:.1f}, max(height, 1) / {h:.1f})"
    x_scale = alt.Scale(domain=alt.ExprRef(f"[{w / 2:.1f} - max(width, 1) / (2 * {k}), "
                                           f"{w / 2:.1f} + max(width, 1) / (2 * {k})]"), nice=False, zero=False)
    y_scale = alt.Scale(domain=alt.ExprRef(f"[0, max(height, 1) / {k}]"), nice=False, zero=False, reverse=True)
    X = alt.X("x:Q", scale=x_scale, axis=None)
    Y = alt.Y("y:Q", scale=y_scale, axis=None)

    cell_px = f"({lay.cell_w:.1f} * {k})"  # ширина клетки сети на экране
    # заголовок не залезет на кружок соседней сети, а «Сеть №1: 17 объявлений» помещается целиком:
    # на узком экране шрифт мельче (ширина такой строки ≈ 10.9 × размер шрифта)
    caption_limit = alt.ExprRef(f"{cell_px} - {CAPTION_DX + 9}")
    caption_size = alt.ExprRef(f"clamp(({cell_px} - {CAPTION_DX + 13}) / 11, 10.5, 13.5)")
    hub_labels_hidden = f"{cell_px} < {HUB_LABELS_MIN_PX}"

    pick = alt.selection_point(name=PICK, fields=["cluster_no"], on="click", clear="dblclick")

    def emphasis(on: float, off: float, hidden: str | None = None):
        """Кликнутая сеть яркая; если клика нет — яркая сеть, выбранная в списке (поле dim).
        hidden — выражение: пока оно истинно, слоя не видно."""
        first = alt.when(hidden).then(alt.value(0)).when(pick, empty=False) if hidden else alt.when(pick, empty=False)
        return (first.then(alt.value(on))
                .when(f"length(data('{PICK}_store')) > 0").then(alt.value(off))
                .when("datum.dim").then(alt.value(off))
                .otherwise(alt.value(on)))

    nodes = pd.DataFrame(lay.nodes)
    edges = pd.DataFrame(lay.edges or [{"x": 0, "y": 0, "x2": 0, "y2": 0, "cluster_no": -1, "dim": False}])
    captions = pd.DataFrame(lay.captions or [{"x": 0, "y": 0, "dot_x": 0, "text": "", "sub": "", "color": INK,
                                              "cluster_no": -1, "dim": False}])
    hub_labels = pd.DataFrame(lay.hub_labels or [{"x": 0, "y": 0, "text": "", "cluster_no": -1, "dim": False}])

    edge_layer = alt.Chart(edges, name="edges").mark_rule(color=EDGE_COLOR, strokeWidth=1.3).encode(
        x=X, y=Y, x2="x2:Q", y2="y2:Q",
        opacity=emphasis(1.0, 0.25),
    )
    node_layer = alt.Chart(nodes, name="nodes").mark_point(
        filled=True, stroke="#ffffff", strokeWidth=2, strokeOpacity=1, cursor="pointer",
    ).encode(
        x=X, y=Y,
        color=alt.Color("color:N", scale=None),
        shape=alt.Shape("shape:N", scale=None),
        size=alt.Size("size:Q", scale=None),
        opacity=emphasis(1.0, 0.2),
        tooltip=[alt.Tooltip("title:N", title="Узел"), alt.Tooltip("info:N", title="Подробно")],
    ).add_params(pick)
    halo = alt.Chart(hub_labels, name="hub_halo").mark_text(
        fontSize=10.5, fill="#ffffff", stroke="#ffffff", strokeWidth=4, strokeJoin="round", baseline="middle",
    ).encode(x=X, y=Y, text="text:N", opacity=emphasis(0.9, 0.3, hub_labels_hidden))
    hub_text = alt.Chart(hub_labels, name="hub_text").mark_text(
        fontSize=10.5, color=INK_2, baseline="middle",
    ).encode(x=X, y=Y, text="text:N", opacity=emphasis(1.0, 0.3, hub_labels_hidden))
    DOT_X = alt.X("dot_x:Q", scale=x_scale, axis=None)
    cap_dot = alt.Chart(captions, name="caption_dot").mark_point(filled=True, size=110, shape="circle").encode(
        x=DOT_X, y=Y, color=alt.Color("color:N", scale=None),
        opacity=emphasis(1.0, 0.3),
    )
    cap_text = alt.Chart(captions, name="caption").mark_text(
        align="left", baseline="middle", dx=CAPTION_DX, fontSize=caption_size, fontWeight=600, color=INK,
        limit=caption_limit,
    ).encode(x=DOT_X, y=Y, text="text:N", opacity=emphasis(1.0, 0.35))
    cap_sub = alt.Chart(captions, name="caption_sub").mark_text(
        align="left", baseline="middle", dx=CAPTION_DX, fontSize=12, color=INK_2, dy=17, limit=caption_limit,
    ).encode(x=DOT_X, y=Y, text="sub:N", opacity=emphasis(1.0, 0.35))

    layers = [edge_layer, node_layer, halo, hub_text, cap_dot, cap_text, cap_sub]
    if lay.strip:
        strip = pd.DataFrame([lay.strip])
        layers.append(alt.Chart(strip, name="strip").mark_text(
            align="left", baseline="middle", fontSize=12, color=INK_2,
        ).encode(x=X, y=Y, text="text:N"))
    new_nodes = nodes[nodes["new"]] if "new" in nodes else nodes.iloc[0:0]
    if len(new_nodes):  # свежие сигналы из бота — с кольцом и подписью «новое», чтобы было видно из зала
        layers += [
            alt.Chart(new_nodes, name="new_ring").mark_point(
                filled=False, strokeWidth=3, size=650, shape="circle",
            ).encode(x=X, y=Y, color=alt.Color("color:N", scale=None), opacity=emphasis(1.0, 0.3)),
            alt.Chart(new_nodes, name="new_halo").mark_text(
                text="новое", align="left", baseline="middle", dx=19, fontSize=12, fontWeight=700,
                fill="#ffffff", stroke="#ffffff", strokeWidth=4, strokeJoin="round",
            ).encode(x=X, y=Y, opacity=emphasis(0.9, 0.3)),
            alt.Chart(new_nodes, name="new_text").mark_text(
                text="новое", align="left", baseline="middle", dx=19, fontSize=12, fontWeight=700, color=INK,
            ).encode(x=X, y=Y, opacity=emphasis(1.0, 0.3)),
        ]

    chart = alt.layer(*layers).properties(height=height).configure_view(stroke=None)
    return chart, height


# ---------------------------------------------------------------------------
# Картинка одной сети для отчёта: простой SVG, без скриптов и внешних файлов
# ---------------------------------------------------------------------------
def cluster_svg(snapshot: Snapshot, cluster: Cluster, *, max_width: int = 460) -> str:
    lay = layout_cluster(snapshot, cluster)
    pts = [(x, y) for x, y, _ in lay["contacts"].values()] + list(lay["ads"].values())
    pad = 62  # место под подписи контактов
    x0, x1 = min(p[0] for p in pts) - pad, max(p[0] for p in pts) + pad
    y0, y1 = min(p[1] for p in pts) - 30, max(p[1] for p in pts) + 30
    w, h = x1 - x0, y1 - y0
    color = escape(cluster.color)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.1f} {y0:.1f} {w:.1f} {h:.1f}" '
        f'width="100%" style="max-width:{max_width}px" role="img" '
        f'aria-label="{escape(cluster.caption)}: граф связей объявлений и контактов">',
        f"<title>{escape(cluster.caption)}</title>",
    ]
    for signal_id, (ax, ay) in lay["ads"].items():
        for c in snapshot.by_id[signal_id]["contacts"]:
            if c["id"] in lay["contacts"]:
                hx, hy, _ = lay["contacts"][c["id"]]
                parts.append(f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" '
                             f'stroke="{EDGE_COLOR}" stroke-width="1.3"/>')
    for signal_id, (ax, ay) in lay["ads"].items():
        s = snapshot.by_id[signal_id]
        tip = f"{fmt_time(s['created_at'])} · {RISK_RU[s['risk']]} риск · {short(s['text'], 90)}"
        parts.append(f'<circle cx="{ax:.1f}" cy="{ay:.1f}" r="6" fill="{color}" stroke="#ffffff" '
                     f'stroke-width="2"><title>{escape(tip)}</title></circle>')
    for contact_id, (hx, hy, _) in lay["contacts"].items():
        c = snapshot.contacts[contact_id]
        d = 9
        parts.append(f'<polygon points="{hx:.1f},{hy - d:.1f} {hx + d:.1f},{hy:.1f} {hx:.1f},{hy + d:.1f} '
                     f'{hx - d:.1f},{hy:.1f}" fill="{color}" stroke="#ffffff" stroke-width="2">'
                     f'<title>{escape(pretty_contact(c["value"], c["kind"]))}</title></polygon>')
        lx, ly, text = lay["labels"][contact_id]
        parts.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" dominant-baseline="middle" '
                     f'font-size="10.5" fill="{INK_2}" stroke="#ffffff" stroke-width="4" paint-order="stroke" '
                     f'stroke-linejoin="round">{escape(text)}</text>')
    parts.append("</svg>")
    return "".join(parts)
