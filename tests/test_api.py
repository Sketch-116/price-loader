import io
import os
import re

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.db import Base
from app.main import create_app

PRICE_ROMASHKA = (
    "Прайс ООО Ромашка\nна 01.12.2026\n\n"
    "Артикул;Наименование;Цена, руб.;Остаток\n"
    "00123;Кабель USB-C 1м;1 234,50;15\n"
    "A-77;Зарядка 20W;990;>10\n"
    ";Без артикула;100;1\n"
    "B-1;Плохая цена;договорная;3\n"
).encode("cp1251")


@pytest.fixture
def client(tmp_path):
    # По умолчанию SQLite; для прогона на Postgres задайте TEST_DATABASE_URL
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    app = create_app(url, max_upload_bytes=50_000)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(app.state.engine)
    app.state.engine.dispose()


def upload(client, supplier, content, filename="price.csv"):
    return client.post(
        "/upload",
        data={"supplier": supplier},
        files={"file": (filename, content, "application/octet-stream")},
        follow_redirects=False,
    )


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_index_page_has_upload_form(client):
    r = client.get("/")
    assert r.status_code == 200
    assert 'enctype="multipart/form-data"' in r.text


def test_upload_saves_valid_rows_and_shows_report(client):
    r = upload(client, "Ромашка", PRICE_ROMASHKA)
    assert r.status_code == 303
    report = client.get(r.headers["location"])
    assert report.status_code == 200
    assert re.search(r"Принято строк</span><span class=\"value[^\"]*\">2<", report.text)
    assert re.search(r"Строк с ошибками</span><span class=\"value[^\"]*\">2<", report.text)
    assert "договорная" in report.text

    items = client.get("/api/items").json()
    assert items == [
        {"supplier": "Ромашка", "sku": "00123", "name": "Кабель USB-C 1м", "price": "1234.50", "stock": 15},
        {"supplier": "Ромашка", "sku": "A-77", "name": "Зарядка 20W", "price": "990.00", "stock": 10},
    ]


def test_reupload_replaces_only_that_suppliers_items(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    upload(client, "Лютик", "sku;name;price;stock\nL1;Лампа;50;1\n".encode())
    upload(client, "Ромашка", "sku;name;price;stock\nNEW;Новый;10;1\n".encode())

    skus = {(i["supplier"], i["sku"]) for i in client.get("/api/items").json()}
    assert skus == {("Ромашка", "NEW"), ("Лютик", "L1")}


def test_search_is_case_insensitive_for_cyrillic(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    found = client.get("/api/items", params={"q": "КАБЕЛЬ"}).json()
    assert [i["sku"] for i in found] == ["00123"]
    page = client.get("/items", params={"q": "кабель"})
    assert "Кабель USB-C 1м" in page.text and "Зарядка 20W" not in page.text


def test_filter_by_supplier(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    upload(client, "Лютик", "sku;name;price;stock\nL1;Лампа;50;1\n".encode())
    found = client.get("/api/items", params={"supplier": "Лютик"}).json()
    assert [i["sku"] for i in found] == ["L1"]


def test_file_without_required_columns_is_rejected_and_nothing_saved(client):
    r = upload(client, "Ромашка", "Код;Название\n1;x\n".encode())
    assert r.status_code == 400
    assert "Не найдены колонки" in r.text
    assert client.get("/api/items").json() == []


def test_failed_reupload_keeps_previous_items(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    upload(client, "Ромашка", "Код;Название\n1;x\n".encode())
    assert len(client.get("/api/items").json()) == 2


def test_empty_supplier_is_rejected(client):
    r = upload(client, "   ", PRICE_ROMASHKA)
    assert r.status_code == 400
    assert "поставщик" in r.text.lower()


def test_supplier_in_wrong_encoding_is_rejected(client):
    # curl в Windows шлёт поля формы в cp1251; сервер превращал их в «Ëþòèêîâ» и создавал лишнего поставщика
    b = "XyZ"
    body = (
        f"--{b}\r\nContent-Disposition: form-data; name=\"supplier\"\r\n\r\n".encode()
        + "Лютиков".encode("cp1251")
        + f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"p.csv\"\r\n\r\n".encode()
        + "sku;name;price;stock\nL1;Лампа;50;1\n".encode()
        + f"\r\n--{b}--\r\n".encode()
    )
    r = client.post("/upload", content=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    assert r.status_code == 400
    assert "UTF-8" in r.text
    assert client.get("/api/items").json() == []


def test_supplier_with_latin_letters_is_accepted(client):
    r = upload(client, "Café Supply", "sku;name;price;stock\nL1;x;50;1\n".encode())
    assert r.status_code == 303


def test_too_large_file_is_rejected(client):
    r = upload(client, "Ромашка", b"a" * 50_001)
    assert r.status_code == 413


def test_export_xlsx(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    r = client.get("/items/export.xlsx", params={"supplier": "Ромашка"})
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Поставщик", "Артикул", "Наименование", "Цена", "Остаток")
    assert rows[1] == ("Ромашка", "00123", "Кабель USB-C 1м", 1234.5, 15)
    assert len(rows) == 3


def test_money_ru_format():
    from app.main import money_ru

    assert money_ru(123450) == "1\u202f234,50"
    assert money_ru(99000) == "990,00"
    assert money_ru(5) == "0,05"
    assert money_ru(123456789) == "1\u202f234\u202f567,89"


def test_items_page_shows_prices_in_russian_format(client):
    upload(client, "Ромашка", PRICE_ROMASHKA)
    page = client.get("/items")
    assert "1\u202f234,50" in page.text


def test_stylesheet_is_served(client):
    r = client.get("/static/app.css")
    assert r.status_code == 200
    assert "text/css" in r.headers["content-type"]


def test_nav_marks_current_page(client):
    assert 'href="/items" aria-current="page"' in client.get("/items").text
    assert 'href="/" aria-current="page"' in client.get("/").text


def test_report_without_errors_says_all_rows_accepted(client):
    r = upload(client, "Лютик", "sku;name;price;stock\nL1;Лампа;50;1\n".encode())
    report = client.get(r.headers["location"])
    assert "Все строки приняты" in report.text


def test_unknown_upload_report_is_404(client):
    assert client.get("/uploads/999").status_code == 404
