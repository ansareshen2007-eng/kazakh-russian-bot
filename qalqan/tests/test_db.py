import pytest

from qalqan.analyzer import analyze
from qalqan.db import Database, PrivacyError, hash_text, hash_user_id

SALT = "x" * 32
AD = "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_rabota_kz_1, +7 700 000 00 12"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def test_user_hash_is_stable_salted_and_hides_id():
    h = hash_user_id(424242, SALT)
    assert h == hash_user_id(424242, SALT)
    assert h != hash_user_id(424243, SALT)
    assert h != hash_user_id(424242, "y" * 32)  # другая соль — другой хэш
    assert len(h) == 64 and "424242" not in h


@pytest.mark.parametrize("salt", ["", "короткая"])
def test_short_salt_is_refused(salt):
    with pytest.raises(PrivacyError):
        hash_user_id(1, salt)


def test_text_hash_ignores_case_and_spaces():
    assert hash_text("Сдай  карту\nв аренду") == hash_text("сдай карту в аренду ")


def test_save_and_read_signal(db):
    result = analyze(AD, use_llm=False)
    sid = db.save_signal(AD, result, user_hash=hash_user_id(1, SALT))
    [row] = db.recent_signals()
    assert row["id"] == sid and row["text"] == AD
    assert (row["risk"], row["category"], row["engine"], row["source"]) == ("high", "drop_recruitment", "rules", "shield")
    assert row["signs"] == result.signs and row["mixed"] is False
    assert [c["value"] for c in row["contacts"]] == ["@demo_rabota_kz_1", "+77000000012"]


def test_contacts_are_shared_between_signals(db):
    """Один и тот же контакт в разных объявлениях — одна запись: именно из этого строится граф."""
    for text in ("Карта в аренду! @demo_x1", "Куплю карту, пиши @Demo_X1 или t.me/demo_x1"):
        db.save_signal(text, analyze(text, use_llm=False))
    import sqlite3
    with sqlite3.connect(db.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 2


def test_unique_students_counts_only_shield(db):
    r = analyze(AD, use_llm=False)
    for uid in (1, 1, 2):
        db.save_signal(AD, r, user_hash=hash_user_id(uid, SALT))
    db.save_signal(AD, r, source="demo")
    assert db.count() == 4 and db.count("demo") == 1
    assert db.unique_students() == 2  # два разных студента, демо не считается


def test_clear_demo_keeps_shield(db):
    r = analyze(AD, use_llm=False)
    db.save_signal(AD, r, source="demo")
    db.save_signal("Другое объявление: карту сдай @demo_other", analyze("карту сдай @demo_other", use_llm=False))
    db.clear("demo")
    assert db.count() == 1


def test_recent_signals_after_id(db):
    r = analyze(AD, use_llm=False)
    first = db.save_signal(AD, r)
    second = db.save_signal(AD, r)
    assert [s["id"] for s in db.recent_signals(after_id=first)] == [second]


def test_file_is_created_in_new_folder(tmp_path):
    path = tmp_path / "data" / "nested" / "q.db"
    Database(path).save_signal(AD, analyze(AD, use_llm=False))
    assert path.exists()
