from decimal import Decimal

import pandas as pd
import pytest

from app.normalize import (
    ParseError,
    detect_columns,
    normalize_table,
    parse_price,
    parse_sku,
    parse_stock,
)


# ---------- цена ----------

@pytest.mark.parametrize(
    "raw,expected",
    [
        (100, Decimal("100.00")),
        (99.9, Decimal("99.90")),
        (12.300000000001, Decimal("12.30")),  # артефакт float из Excel
        ("1 234,50", Decimal("1234.50")),
        ("1\u00a0234,50 ₽", Decimal("1234.50")),  # неразрывный пробел + знак рубля
        ("1,234.50", Decimal("1234.50")),
        ("1.234,50", Decimal("1234.50")),
        ("1.234.567", Decimal("1234567.00")),
        ("250 руб.", Decimal("250.00")),
        ("12.5", Decimal("12.50")),
    ],
)
def test_parse_price_valid(raw, expected):
    assert parse_price(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [None, float("nan"), "", "   ", "договорная", "0", -5, "abc12", "1,234", "12,5,6.7.8"],
)
def test_parse_price_invalid(raw):
    with pytest.raises(ParseError):
        parse_price(raw)


# ---------- остаток ----------

@pytest.mark.parametrize(
    "raw,expected",
    [
        (5, 5),
        (5.0, 5),
        ("12", 12),
        ("12 шт", 12),
        ("> 10", 10),
        (">10", 10),
        ("более 10", 10),
        ("10+", 10),
        ("нет", 0),
        ("-", 0),
        (None, 0),
        (float("nan"), 0),
        ("", 0),
    ],
)
def test_parse_stock_valid(raw, expected):
    assert parse_stock(raw) == expected


@pytest.mark.parametrize("raw", [-1, "-3", 2.5, "много", "ожидается"])
def test_parse_stock_invalid(raw):
    with pytest.raises(ParseError):
        parse_stock(raw)


# ---------- артикул ----------

@pytest.mark.parametrize(
    "raw,expected",
    [
        (12345.0, "12345"),
        (777, "777"),
        (" AB-1 ", "AB-1"),
        ("00123", "00123"),  # ведущие нули сохраняются
    ],
)
def test_parse_sku_valid(raw, expected):
    assert parse_sku(raw) == expected


@pytest.mark.parametrize("raw", [None, float("nan"), "", "  "])
def test_parse_sku_invalid(raw):
    with pytest.raises(ParseError):
        parse_sku(raw)


# ---------- поиск колонок ----------

def _df(rows):
    return pd.DataFrame(rows, dtype=object)


def test_detect_columns_finds_header_below_title_rows():
    df = _df(
        [
            ["Прайс ООО Ромашка", None, None, None],
            ["на 01.12.2026", None, None, None],
            [None, None, None, None],
            ["Остаток", "Артикул", "Наименование товара", "Цена, руб."],
            [5, "A1", "Товар", "100"],
        ]
    )
    header_row, mapping = detect_columns(df)
    assert header_row == 3
    assert mapping == {"stock": 0, "sku": 1, "name": 2, "price": 3}


def test_detect_columns_understands_synonyms():
    df = _df([["Код товара", "Номенклатура", "Оптовая цена", "Кол-во"]])
    _, mapping = detect_columns(df)
    assert mapping == {"sku": 0, "name": 1, "price": 2, "stock": 3}


def test_detect_columns_reports_missing_required_columns():
    df = _df([["Код", "Название"], ["1", "x"]])
    with pytest.raises(ParseError) as exc:
        detect_columns(df)
    assert "цена" in str(exc.value)
    assert "остаток" in str(exc.value)


# ---------- нормализация таблицы ----------

def test_normalize_table_end_to_end():
    df = _df(
        [
            ["Прайс", None, None, None],
            ["Артикул", "Наименование", "Цена", "Остаток"],
            ["00123", "Кабель USB-C 1м", "1 234,50", "15"],
            [None, None, None, None],  # пустая строка пропускается молча
            ["A-77", " Зарядка 20W ", 990, ">10"],
            [None, "Без артикула", "100", "1"],
            ["B-1", "Плохая цена", "договорная", "много"],
            ["00123", "Дубль", "5", "1"],
            ["C-3", None, "10", "1"],
        ]
    )
    result = normalize_table(df)

    assert result.header_row == 1
    assert result.items == [
        {"sku": "00123", "name": "Кабель USB-C 1м", "price": Decimal("1234.50"), "stock": 15},
        {"sku": "A-77", "name": "Зарядка 20W", "price": Decimal("990.00"), "stock": 10},
    ]
    # номера строк как в Excel (с 1)
    errors = {e.row: e.message for e in result.errors}
    assert set(errors) == {6, 7, 8, 9}
    assert "артикул" in errors[6]
    assert "договорная" in errors[7] and "много" in errors[7]  # обе ошибки в одной строке
    assert "дубль" in errors[8].lower() and "3" in errors[8]  # ссылка на первую строку
    assert "наименование" in errors[9]
    assert result.rows_total == 6
