import io

import openpyxl
import pytest

from app.normalize import ParseError
from app.reader import read_table


def _cells(df):
    return [[None if v is None or v != v else v for v in row] for row in df.itertuples(index=False)]


def test_reads_cp1251_csv_with_semicolon_and_ragged_rows():
    content = "Прайс Ромашка\nАртикул;Наименование;Цена;Остаток\n001;Кабель;1 234,50;5\n".encode("cp1251")
    df = read_table(content, "price.csv")
    rows = _cells(df)
    assert rows[1] == ["Артикул", "Наименование", "Цена", "Остаток"]
    assert rows[2] == ["001", "Кабель", "1 234,50", "5"]


def test_reads_utf8_bom_csv_with_comma():
    content = "\ufeffsku,name,price,stock\nA1,Товар,\"1,5\",3\n".encode("utf-8")
    rows = _cells(read_table(content, "PRICE.CSV"))
    assert rows[0] == ["sku", "name", "price", "stock"]
    assert rows[1] == ["A1", "Товар", "1,5", "3"]


def test_reads_xlsx_and_keeps_text_sku():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Артикул", "Наименование", "Цена", "Остаток"])
    ws.append(["00123", "Кабель", 99.9, 4])
    buf = io.BytesIO()
    wb.save(buf)

    rows = _cells(read_table(buf.getvalue(), "price.xlsx"))
    assert rows[1][0] == "00123"
    assert rows[1][2] == 99.9


@pytest.mark.parametrize("filename", ["price.pdf", "price", "price.xls"])
def test_rejects_unsupported_format(filename):
    with pytest.raises(ParseError):
        read_table(b"whatever", filename)


def test_rejects_broken_xlsx():
    with pytest.raises(ParseError):
        read_table(b"not a zip", "price.xlsx")


def test_rejects_empty_file():
    with pytest.raises(ParseError):
        read_table(b"", "price.csv")
