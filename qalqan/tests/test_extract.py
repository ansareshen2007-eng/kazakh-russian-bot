import pytest

from qalqan.analyzer.extract import extract_contacts


def values(text):
    return [(c.kind, c.value) for c in extract_contacts(text)]


@pytest.mark.parametrize("text,expected", [
    ("Пиши @Demo_Rabota_KZ_1", [("telegram", "@demo_rabota_kz_1")]),
    ("t.me/demo_rabota_kz_1 и https://t.me/Demo_Rabota_KZ_1", [("telegram", "@demo_rabota_kz_1")]),
    ("Чат: t.me/+AbC123 или t.me/joinchat/XyZ", [("link", "t.me/+AbC123"), ("link", "t.me/joinchat/XyZ")]),
    ("+7 000 000 02 12, 8(000)000-02-13, 80000000214",
     [("phone", "+70000000212"), ("phone", "+70000000213"), ("phone", "+70000000214")]),
    ("WhatsApp: wa.me/70000000216", [("phone", "+70000000216")]),
    ("Почта hr@demo.kz", [("email", "hr@demo.kz")]),
    ("Ссылка https://Demo.kz/jobs?id=5. И bit.ly/demo-kaspi!",
     [("link", "demo.kz/jobs?id=5"), ("link", "bit.ly/demo-kaspi")]),
    ("Зарплата 220 000 тг, график 5/2", []),
])
def test_extract(text, expected):
    assert values(text) == expected


def test_same_contact_counted_once():
    assert len(extract_contacts("@demo_x1 @Demo_X1 t.me/demo_x1")) == 1
