"""Чтение загруженного файла (CSV или XLSX) в таблицу «как есть», без заголовков."""

import csv
import io
import zipfile
from pathlib import PurePath

import openpyxl
import pandas as pd

from app.normalize import ParseError

CSV_DELIMITERS = [";", "\t", ","]  # при равенстве выигрывает первый
CSV_SAMPLE_LINES = 30


def read_table(content: bytes, filename: str) -> pd.DataFrame:
    if not content.strip():
        raise ParseError("Файл пустой.")
    ext = PurePath(filename or "").suffix.lower()
    if ext == ".csv":
        rows = _read_csv(content)
    elif ext == ".xlsx":
        rows = _read_xlsx(content)
    elif ext == ".xls":
        raise ParseError("Формат .xls не поддерживается. Сохраните файл как .xlsx или .csv.")
    else:
        raise ParseError(f"Неподдерживаемый формат «{ext or 'без расширения'}». Нужен .xlsx или .csv.")

    # Пустые строки не удаляем, чтобы номера строк в отчёте совпадали с Excel
    if not any(v is not None for r in rows for v in r):
        raise ParseError("В файле нет данных.")
    width = max(len(r) for r in rows)
    return pd.DataFrame([list(r) + [None] * (width - len(r)) for r in rows], dtype=object)


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1251")  # Excel в русской Windows сохраняет CSV так


def _detect_delimiter(text: str) -> str:
    lines = text.splitlines()[:CSV_SAMPLE_LINES]
    best = max(CSV_DELIMITERS, key=lambda d: max((line.count(d) for line in lines), default=0))
    return best


def _read_csv(content: bytes) -> list[list]:
    text = _decode(content)
    reader = csv.reader(io.StringIO(text), delimiter=_detect_delimiter(text))
    return [[cell if cell.strip() else None for cell in row] for row in reader]


def _read_xlsx(content: bytes) -> list[list]:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        raise ParseError("Не удалось открыть файл Excel: файл повреждён или это не .xlsx.") from exc
    try:
        ws = wb.worksheets[0]
        return [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
