"""legal.yaml — единственный источник юридических фактов. Проверяем полноту и что TODO не видны студентам."""
from typing import get_args

from qalqan import legal
from qalqan.schema import LegalKey


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def test_every_key_has_texts_in_both_languages():
    for key in get_args(LegalKey):
        for lang in ("ru", "kk"):
            n = legal.note(key, lang)
            assert n["title"] and n["text"]
            assert legal.actions(key, lang)


def test_verified_facts_present():
    ru = legal.note("drop_232_1", "ru")["text"]
    assert "232-1" in ru and "16 сентября 2025" in ru and "7 лет" in ru and "конфискацией" in ru
    assert "232-1" in legal.note("drop_232_1", "kk")["text"]
    assert any("102" in line for line in legal.where_to_go("ru"))
    assert legal.load_legal()["facts"]["police_phone"] == "102"


def test_no_todo_in_visible_texts():
    for s in _strings(legal.load_legal()):
        assert "TODO" not in s, f"непроверенный текст виден студентам: {s[:60]}"
