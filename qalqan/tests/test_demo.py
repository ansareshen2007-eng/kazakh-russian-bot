"""Демо-датасет (этап 3): всё вымышлено, сети связаны контактами, загрузка в базу не ломает данные бота."""
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from qalqan.analyzer import analyze, extract_contacts
from qalqan.analyzer.rules import language_profile
from qalqan.db import Database
from qalqan.demo import generate_dataset as gen
from qalqan.demo import load
from qalqan.schema import Analysis

DATA = load.load_dataset()
ADS = DATA["ads"]
NETWORKS = {n["id"]: n for n in DATA["networks"]}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def contacts(ad) -> set[tuple[str, str]]:
    return {(c.kind, c.value) for c in extract_contacts(ad["text"])}


def graph() -> nx.Graph:
    """Тот же принцип, что будет в Мече: узлы — объявления и контакты, ребро = «в объявлении есть контакт»."""
    g = nx.Graph()
    for ad in ADS:
        g.add_node(("ad", ad["id"]))
        for kind, value in contacts(ad):
            g.add_edge(("ad", ad["id"]), (kind, value))
    return g


# ---------------- сам файл ----------------
def test_file_is_what_generator_makes():
    assert gen.build_dataset() == DATA  # dataset.json не правили руками и он не устарел


def test_generator_is_deterministic():
    assert gen.build_dataset() == gen.build_dataset()


def test_size_and_mix():
    assert 60 <= len(ADS) <= 100
    kinds = Counter(a["kind"] for a in ADS)
    assert kinds["network"] >= 40 and kinds["single"] >= 8 and kinds["safe"] >= 12
    assert len({a["id"] for a in ADS}) == len(ADS)
    assert set(NETWORKS) == {"A", "B", "C", "D"}
    for net in NETWORKS.values():
        assert net["ads"] == sum(a["network"] == net["id"] for a in ADS) >= 8


# ---------------- всё вымышленное ----------------
def test_marked_as_fictional():
    assert "ВЫМЫШЛЕННЫЕ" in DATA["notice"]
    for ad in ADS:
        assert ad["channel"].endswith("(демо)"), ad["channel"]
        assert "@" not in ad["channel"] and "t.me" not in ad["channel"]


@pytest.mark.parametrize("ad", ADS, ids=[a["id"] for a in ADS])
def test_every_contact_is_fake(ad):
    found = contacts(ad)
    assert found, "у каждого объявления должен быть контакт"
    for kind, value in found:
        if kind == "telegram":
            assert value.startswith("@demo_"), value
        elif kind == "phone":
            assert value.startswith("+7000"), value  # кода 000 в нумерации +7 нет
        elif kind == "link":
            assert value.split("/")[0].endswith(".example"), value
        elif kind == "email":
            assert value.endswith(".example"), value
        else:
            pytest.fail(f"неожиданный тип контакта {kind}")


def test_no_real_brands():
    brands = ("kaspi", "каспи", "halyk", "халык", "jusan", "forte", "bereke", "береке", "freedom", "сбер",
              "kcell", "beeline", "tele2", "olx", "kolesa", "аууэс", "aues", "кбту", "kbtu", "казну", "kaznu")
    for ad in ADS:
        low = ad["text"].lower()
        assert not [b for b in brands if b in low], ad["id"]


# ---------------- граф: сети отдельно, одиночки отдельно ----------------
def test_each_network_is_one_connected_group():
    g = graph()
    for net_id, net in NETWORKS.items():
        net_ads = {("ad", a["id"]) for a in ADS if a["network"] == net_id}
        component = nx.node_connected_component(g, next(iter(net_ads)))
        assert {n for n in component if n[0] == "ad"} == net_ads, f"сеть {net_id} распалась или слиплась с другой"
        assert {n[1] for n in component if n[0] != "ad"} == set(net["contacts"])


def test_singles_and_safe_ads_are_not_linked_to_anyone():
    g = graph()
    for ad in ADS:
        if ad["kind"] in ("single", "safe"):
            component = nx.node_connected_component(g, ("ad", ad["id"]))
            assert {n for n in component if n[0] == "ad"} == {("ad", ad["id"])}, ad["id"]


def test_graph_has_exactly_four_big_clusters():
    big = [c for c in nx.connected_components(graph()) if sum(n[0] == "ad" for n in c) > 1]
    assert len(big) == 4


# ---------------- анализатор на датасете ----------------
@pytest.mark.parametrize("ad", ADS, ids=[a["id"] for a in ADS])
def test_rules_flag_ads_as_intended(ad):
    r = analyze(ad["text"], use_llm=False)
    if ad["kind"] == "safe":
        assert (r.risk, r.category) == ("low", "safe"), f"{ad['id']}: ложная тревога, признаки {r.signs}"
    else:
        assert r.risk != "low", f"{ad['id']}: пропуск, score {r.score}"
    if ad["network"] in ("A", "B", "C"):
        assert r.category == "drop_recruitment"
    elif ad["network"] == "D":
        assert r.category == "phishing"


def test_most_network_ads_are_high_risk():
    risks = Counter(analyze(a["text"], use_llm=False).risk for a in ADS if a["kind"] == "network")
    assert risks["high"] >= 0.8 * sum(risks.values())


def test_languages_ru_kk_and_mixed_are_present():
    profiles = [language_profile(a["text"]) for a in ADS]
    assert sum(lang == "ru" and not mixed for lang, mixed in profiles) >= 20
    assert sum(lang == "kk" and not mixed for lang, mixed in profiles) >= 8
    assert sum(mixed for _, mixed in profiles) >= 6


# ---------------- загрузка в базу ----------------
@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "demo.db")


def rows(db, sql, *args):
    with sqlite3.connect(db.path) as conn:
        return conn.execute(sql, args).fetchall()


def save_from_bot(db, text):
    return db.save_signal(text, analyze(text, use_llm=False), user_hash="h" * 64)


def test_load_writes_all_ads(db):
    risks = load.load_into(db, DATA, now=NOW)
    assert db.count("demo") == len(ADS) and sum(risks.values()) == len(ADS)
    [(engines,)] = rows(db, "SELECT GROUP_CONCAT(DISTINCT engine) FROM signals")
    assert engines == "rules"
    [(no_user,)] = rows(db, "SELECT COUNT(*) FROM signals WHERE user_hash IS NULL AND source = 'demo'")
    assert no_user == len(ADS)  # у демо-объявлений нет «студента»


def test_dates_are_last_month_and_in_order(db):
    load.load_into(db, DATA, now=NOW)
    stamps = [datetime.fromisoformat(s) for (s,) in rows(db, "SELECT created_at FROM signals ORDER BY id")]
    assert stamps == sorted(stamps)  # id растут вместе со временем, как у настоящих сигналов
    assert all(NOW - timedelta(days=31) <= s <= NOW for s in stamps)


def test_reload_replaces_demo_and_keeps_bot_signals(db):
    save_from_bot(db, "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_someone_else")
    load.load_into(db, DATA, now=NOW)
    load.load_into(db, DATA, now=NOW)  # второй раз — без дублей
    assert db.count("demo") == len(ADS) and db.count("shield") == 1
    [(dupes,)] = rows(db, "SELECT COUNT(*) - COUNT(DISTINCT kind || value) FROM contacts")
    assert dupes == 0


def test_wipe_all_clears_bot_signals_too(db):
    save_from_bot(db, "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_someone_else")
    load.load_into(db, DATA, now=NOW, wipe_all=True)
    assert db.count("shield") == 0 and db.count("demo") == len(ADS)


def test_new_bot_signal_sticks_to_existing_network(db):
    """Задел для этапа 5: студент пересылает объявление с контактом сети A — оно связывается с той же сетью."""
    load.load_into(db, DATA, now=NOW)
    [(contact_id,)] = rows(db, "SELECT id FROM contacts WHERE value = '@demo_rabota_kz_1'")
    signal_id = save_from_bot(db, "Срочно! Карту в аренду, 15 000 тг в день. Пиши @demo_rabota_kz_1")
    linked = [cid for (cid,) in rows(db, "SELECT contact_id FROM links WHERE signal_id = ?", signal_id)]
    assert linked == [contact_id]  # тот же контакт, а не новый — значит, в графе это та же сеть


def test_cli_prints_summary(db, monkeypatch, capsys):
    monkeypatch.setattr(load, "Database", lambda: db)
    assert load.main([]) == 0
    out = capsys.readouterr().out
    assert f"Загружено вымышленных объявлений: {len(ADS)}" in out
    assert "Сеть A «Аренда карт»" in out and "придуманы" in out


def test_loaded_signals_parse_back(db):
    load.load_into(db, DATA, now=NOW)
    for item in db.recent_signals(limit=len(ADS)):
        assert item["contacts"] and isinstance(item["signs"], list)
        Analysis.model_validate({**{k: item[k] for k in ("risk", "score", "category", "language", "signs",
                                                         "explanation")},
                                 "legal_note_key": "safe", "actions": []})
