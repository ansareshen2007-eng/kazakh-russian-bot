"""Меч, граф связей: сети находятся правильно, номера и узлы не «прыгают», картинки безопасные."""
import math
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pytest

from qalqan.analyzer import analyze
from qalqan.db import Database
from qalqan.demo import load
from qalqan.sword.graph import (ADS_FORMS, CONTACTS_FORMS, MIN_DIST, OTHER_COLOR, PALETTE, PICK, build_snapshot,
                                cluster_svg, count, graph_chart, layout_graph, plural, pretty_contact, top_signs)

DATA = load.load_dataset()
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
START = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def sig(i, risk="high", contacts=(), *, text=None, category="drop_recruitment", source="demo"):
    """Сигнал в том виде, в каком его отдаёт Database.all_signals()."""
    return {"id": i, "created_at": (START + timedelta(minutes=i)).isoformat(), "source": source,
            "channel": "Канал (демо)", "text": text or f"Объявление {i}", "risk": risk, "score": 80,
            "category": category, "language": "ru", "mixed": False, "engine": "rules", "signs": [],
            "explanation": "", "contacts": [{"id": c, "kind": "telegram", "value": f"@demo_c{c}"} for c in contacts]}


def load_demo(path) -> Database:
    db = Database(path)
    load.load_into(db, DATA, now=NOW)
    return db


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    return build_snapshot(load_demo(tmp_path_factory.mktemp("graph") / "q.db").all_signals())


# ---------------- сети ----------------
def test_four_demo_networks_found_exactly(snap):
    assert len(snap.clusters) == len(DATA["networks"]) == 4
    for net in DATA["networks"]:
        matches = [c for c in snap.clusters
                   if {snap.contacts[i]["value"] for i in c.contact_ids} == set(net["contacts"])]
        assert len(matches) == 1, net["id"]
        assert len(matches[0].signal_ids) == net["ads"]


def test_numbers_captions_and_colors(snap):
    assert [c.number for c in snap.clusters] == [1, 2, 3, 4]
    first = snap.cluster(1)
    assert "@demo_arenda_kart" in {snap.contacts[i]["value"] for i in first.contact_ids}  # сеть A «Аренда карт»
    assert first.caption == "Сеть №1: 16 объявлений, 3 контакта"
    assert first.category_ru == "вербовка дропперов"
    assert snap.cluster(4).category == "phishing"
    assert [c.color for c in snap.clusters] == list(PALETTE[:4])


def test_singles_are_everything_else(snap):
    in_networks = sum(len(c.signal_ids) for c in snap.clusters)
    singles = snap.singles()
    assert in_networks + len(singles) == len(snap.signals) == len(DATA["ads"])
    assert all(not snap.cluster_of.get(s["id"]) for s in singles)


@pytest.mark.parametrize("n, word", [(0, "объявлений"), (1, "объявление"), (2, "объявления"), (4, "объявления"),
                                     (5, "объявлений"), (11, "объявлений"), (14, "объявлений"),
                                     (21, "объявление"), (22, "объявления"), (25, "объявлений"),
                                     (101, "объявление"), (111, "объявлений"), (112, "объявлений")])
def test_plural(n, word):
    assert plural(n, ADS_FORMS) == word
    assert count(n, ADS_FORMS) == f"{n} {word}"


def test_count_contacts():
    assert count(3, CONTACTS_FORMS) == "3 контакта" and count(1, CONTACTS_FORMS) == "1 контакт"


def test_two_safe_ads_with_same_contact_are_not_a_network():
    snap = build_snapshot([sig(1, "low", [1]), sig(2, "low", [1])])
    assert snap.clusters == [] and len(snap.singles()) == 2
    snap = build_snapshot([sig(1, "low", [1]), sig(2, "low", [1]), sig(3, "medium", [1])])
    assert len(snap.clusters) == 1 and snap.clusters[0].signal_ids == (1, 2, 3)


def test_one_risky_ad_alone_is_not_a_network():
    assert build_snapshot([sig(1, "high", [1, 2])]).clusters == []


def test_main_category():
    drop_and_phishing = build_snapshot([sig(1, contacts=[1], category="phishing"), sig(2, contacts=[1])])
    assert drop_and_phishing.clusters[0].category == "drop_recruitment"  # поровну — дропперство важнее
    mostly_phishing = build_snapshot([sig(1, contacts=[1], category="phishing"),
                                      sig(2, contacts=[1], category="phishing"), sig(3, contacts=[1])])
    assert mostly_phishing.clusters[0].category == "phishing"


def test_colors_go_in_fixed_order_then_gray():
    signals = [s for k in range(10) for s in (sig(2 * k + 1, contacts=[k]), sig(2 * k + 2, contacts=[k]))]
    colors = [c.color for c in build_snapshot(signals).clusters]
    assert colors == [*PALETTE, OTHER_COLOR, OTHER_COLOR]


def test_new_network_from_old_singles_gets_next_number():
    """Новое объявление связало старое одиночное с собой — старые сети не меняют номер и цвет."""
    before = build_snapshot([sig(1, contacts=[1]), sig(2, contacts=[2]), sig(3, contacts=[2])])
    assert [c.signal_ids for c in before.clusters] == [(2, 3)]
    after = build_snapshot([sig(1, contacts=[1]), sig(2, contacts=[2]), sig(3, contacts=[2]), sig(4, contacts=[1])])
    assert [(c.number, c.signal_ids, c.color) for c in after.clusters] == [
        (1, (2, 3), PALETTE[0]), (2, (1, 4), PALETTE[1])]


def test_cluster_key_depends_only_on_contacts():
    a = build_snapshot([sig(1, contacts=[1, 2]), sig(2, contacts=[2])]).clusters[0]
    b = build_snapshot([sig(1, contacts=[1, 2]), sig(2, contacts=[2]), sig(3, contacts=[1])]).clusters[0]
    assert a.key == b.key and len(a.key) == 12


# ---------------- раскладка ----------------
def test_layout_is_deterministic(snap):
    assert layout_graph(snap) == layout_graph(snap)
    assert graph_chart(snap)[0].to_dict() == graph_chart(snap)[0].to_dict()


def test_network_titles_keep_the_ad_count_on_the_first_line(snap):
    """На узком экране обрезается вторая строка подписи сети, а число объявлений видно всегда."""
    first = layout_graph(snap).captions[0]
    assert first["text"] == "Сеть №1: 16 объявлений"
    assert first["sub"] == "3 контакта · вербовка дропперов"


def test_nodes_do_not_overlap(snap):
    nodes = [n for n in layout_graph(snap).nodes if n["cluster_no"]]
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            assert math.dist((a["x"], a["y"]), (b["x"], b["y"])) >= MIN_DIST - 0.01, (a["id"], b["id"])


def test_new_ad_sticks_to_its_network_and_nothing_moves(tmp_path):
    """Сценарий этапа 5: студент пересылает объявление с контактом сети №1."""
    db = load_demo(tmp_path / "q.db")
    before = layout_graph(build_snapshot(db.all_signals()))
    text = "Срочно! Карту в аренду, 15 000 тг в день. Пиши @demo_rabota_kz_1"
    new_id = db.save_signal(text, analyze(text, use_llm=False), user_hash="h" * 64)

    snap = build_snapshot(db.all_signals())
    assert snap.cluster_of[new_id] == 1
    assert snap.cluster(1).caption == "Сеть №1: 17 объявлений, 3 контакта"
    after = layout_graph(snap, highlight={new_id})
    old = {n["id"]: (n["x"], n["y"]) for n in before.nodes}
    new = {n["id"]: (n["x"], n["y"]) for n in after.nodes}
    assert {k: new[k] for k in old} == old  # старые узлы стоят на месте
    [added] = [n for n in after.nodes if n["id"] == f"s{new_id}"]
    assert added["new"] and added["cluster_no"] == 1 and added["size"] > 115


def test_selected_network_is_bright_others_dim(snap):
    lay = layout_graph(snap, selected=2)
    assert all(n["dim"] == (n["cluster_no"] != 2) for n in lay.nodes)
    assert all(not n["dim"] for n in layout_graph(snap).nodes)


def find_named(obj, name):
    if isinstance(obj, dict):
        if obj.get("name") == name:
            return True
        return any(find_named(v, name) for v in obj.values())
    if isinstance(obj, list):
        return any(find_named(v, name) for v in obj)
    return False


def test_chart_has_click_selection_and_sane_height(snap):
    chart, height = graph_chart(snap, selected=1)
    spec = chart.to_dict()
    assert find_named(spec, PICK)  # клик по узлу выбирает сеть
    assert 300 <= height <= 760


def test_chart_works_on_empty_and_tiny_data():
    for signals in ([], [sig(1, "low")], [sig(1, contacts=[1]), sig(2, contacts=[1])]):
        chart, height = graph_chart(build_snapshot(signals))
        assert chart.to_dict() and height >= 300


def vega_eval(expr: str, width: float, height: float):
    """Выражение Vega из графика — посчитать в Python: там только min, max, clamp и арифметика."""
    env = {"min": min, "max": max, "clamp": lambda v, lo, hi: max(lo, min(hi, v)), "width": width, "height": height}
    return eval(expr, {"__builtins__": {}}, env)


@pytest.mark.parametrize("width, labels", [(598, False), (678, False), (1270, True)],
                         ids=["половина-проектора-1280", "половина-экрана-Mac-15", "весь-экран-Mac"])
def test_narrow_screen_hides_contact_labels_and_keeps_titles_whole(snap, width, labels):
    """На половине экрана подписи контактов налезали бы друг на друга — их не видно, а «Сеть №1: 17 объявлений»
    помещается целиком: шрифт мельче (строка ≈ 10.9 px на пункт шрифта — замерено в браузере).
    width — ширина графика в Vega: замер в браузере минус поля 2 × 5 px."""
    chart, height = graph_chart(snap)
    layers = {layer.get("name"): layer for layer in chart.to_dict()["layer"]}
    for name in ("hub_text", "hub_halo"):
        hide = layers[name]["encoding"]["opacity"]["condition"][0]
        assert hide["value"] == 0 and vega_eval(hide["test"], width, height) == (not labels)
    caption = layers["caption"]["mark"]
    size = vega_eval(caption["fontSize"]["expr"], width, height)
    limit = vega_eval(caption["limit"]["expr"], width, height)
    assert 10.5 <= size <= 13.5 and 10.9 * size + 2 < limit, (size, limit)
    assert size == 13.5 or not labels  # на весь экран — обычный размер


def test_top_signs(snap):
    signs = top_signs(snap.cluster_signals(snap.cluster(1)))
    assert 1 <= len(signs) <= 3
    assert [n for _, n in signs] == sorted((n for _, n in signs), reverse=True)


# ---------------- картинка для отчёта ----------------
def test_cluster_svg_is_valid_and_escaped():
    evil = '<script>alert("x")</script> & «кавычки»'
    snap = build_snapshot([sig(1, contacts=[1], text=evil), sig(2, contacts=[1, 2])])
    svg = cluster_svg(snap, snap.clusters[0])
    root = ET.fromstring(svg)  # корректный XML
    assert root.tag.endswith("svg")
    assert "<script" not in svg and "&lt;script&gt;" in svg
    assert svg.count("<circle") == 2 and svg.count("<polygon") == 2


def test_pretty_contact():
    assert pretty_contact("+70000000011", "phone") == "+7 000 000 00 11"
    assert pretty_contact("@demo_x", "telegram") == "@demo_x"
    assert pretty_contact("bank-bonus.example/login", "link") == "bank-bonus.example/login"


# ---------------- база для панели ----------------
def test_all_signals_without_student_data_and_version(tmp_path):
    db = Database(tmp_path / "q.db")
    assert db.version() == (0, 0) and db.all_signals() == []
    text = "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_rabota_kz_1"
    secret = "f" * 64
    new_id = db.save_signal(text, analyze(text, use_llm=False), user_hash=secret)
    [item] = db.all_signals()
    assert "user_hash" not in item and secret not in repr(item)
    assert item["id"] == new_id and item["contacts"][0]["value"] == "@demo_rabota_kz_1"
    assert isinstance(item["signs"], list) and isinstance(item["mixed"], bool)
    assert db.version() == (new_id, 1)
