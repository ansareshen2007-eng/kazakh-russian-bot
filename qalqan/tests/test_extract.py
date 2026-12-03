import pytest

from qalqan.analyzer.extract import extract_contacts


def values(text):
    return [(c.kind, c.value) for c in extract_contacts(text)]


@pytest.mark.parametrize("text,expected", [
    ("Пиши @Demo_Rabota_KZ_1", [("telegram", "@demo_rabota_kz_1")]),
    ("t.me/demo_rabota_kz_1 и https://t.me/Demo_Rabota_KZ_1", [("telegram", "@demo_rabota_kz_1")]),
    ("Чат: t.me/+AbC123 или t.me/joinchat/XyZ", [("link", "t.me/+AbC123"), ("link", "t.me/joinchat/XyZ")]),
    ("+7 700 000 00 12, 8(701)000-00-13, 87050000014",
     [("phone", "+77000000012"), ("phone", "+77010000013"), ("phone", "+77050000014")]),
    ("WhatsApp: wa.me/77470000016", [("phone", "+77470000016")]),
    ("Почта hr@demo.kz", [("email", "hr@demo.kz")]),
    ("Ссылка https://Demo.kz/jobs?id=5. И bit.ly/demo-kaspi!",
     [("link", "demo.kz/jobs?id=5"), ("link", "bit.ly/demo-kaspi")]),
    ("Зарплата 220 000 тг, график 5/2", []),
])
def test_extract(text, expected):
    assert values(text) == expected


def test_same_contact_counted_once():
    assert len(extract_contacts("@demo_x1 @Demo_X1 t.me/demo_x1")) == 1
