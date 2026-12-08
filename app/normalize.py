"""Приведение строк прайса поставщика к единому виду: артикул, наименование, цена, остаток."""

import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import pandas as pd

CENT = Decimal("0.01")
HEADER_SCAN_ROWS = 30

FIELD_LABELS = {"sku": "артикул", "name": "наименование", "price": "цена", "stock": "остаток"}

# Порядок важен: "Код товара" должен стать артикулом, а не наименованием.
FIELD_PATTERNS = {
    "sku": re.compile(r"артикул|\bкод\b|\bарт\b|\bsku\b|\barticle\b"),
    "price": re.compile(r"\bцена\b|\bстоимость\b|\bprice\b"),
    "stock": re.compile(r"остат|\bкол-?во\b|\bколичество\b|\bналичие\b|\bstock\b|\bqty\b|\bquantity\b"),
    "name": re.compile(r"наименован|назван|номенклатур|\bтовар|\bname\b|\bproduct\b"),
}

_CURRENCY = re.compile(r"₽|руб\.?|р\.|rub", re.IGNORECASE)
_SPACES = re.compile(r"[\s\u00a0\u202f]+")
_STOCK = re.compile(r"^(?:>|более|больше|свыше)?\s*(\d+)\s*\+?$")
_STOCK_ZERO = {"нет", "-", "—", "0", "отсутствует"}
_THOUSANDS_GROUPS = re.compile(r"^\d{1,3}(?:[.,]\d{3})+$")


class ParseError(ValueError):
    """Ошибка разбора значения или файла; текст сообщения показывается пользователю."""


@dataclass
class RowError:
    row: int  # номер строки как в Excel, с 1
    message: str


@dataclass
class NormalizeResult:
    header_row: int  # индекс строки заголовка в таблице, с 0
    items: list[dict] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    rows_total: int = 0


def is_blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def parse_price(raw) -> Decimal:
    if is_blank(raw):
        raise ParseError("пустая цена")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = Decimal(repr(raw))
    else:
        value = _parse_price_text(str(raw))
    value = value.quantize(CENT, rounding=ROUND_HALF_UP)
    if value <= 0:
        raise ParseError(f"цена должна быть больше нуля: «{raw}»")
    return value


def _parse_price_text(raw: str) -> Decimal:
    text = _SPACES.sub("", _CURRENCY.sub("", raw))
    bad = ParseError(f"некорректная цена «{raw}»")
    if not text or not re.fullmatch(r"[\d.,]+", text) or not text[0].isdigit():
        raise bad

    if _THOUSANDS_GROUPS.match(text) and text.count(text[-4]) > 1:
        # 1.234.567 или 1,234,567: только разделители тысяч
        return _to_decimal(re.sub(r"[.,]", "", text), bad)

    separators = [c for c in text if c in ".,"]
    if not separators:
        return _to_decimal(text, bad)

    decimal_sep = separators[-1]
    thousands = {c for c in separators[:-1]}
    if decimal_sep in thousands or len(thousands) > 1:
        raise bad
    whole, frac = text.rsplit(decimal_sep, 1)
    if not thousands and len(frac) == 3:
        # «1,234» может быть и 1.234, и 1234: не угадываем
        raise ParseError(f"неоднозначная цена «{raw}»")
    whole = whole.replace(next(iter(thousands)), "") if thousands else whole
    return _to_decimal(f"{whole}.{frac}", bad)


def _to_decimal(text: str, error: ParseError) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation:
        raise error from None


def parse_stock(raw) -> int:
    if is_blank(raw):
        return 0
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if raw < 0 or raw != int(raw):
            raise ParseError(f"некорректный остаток «{raw}»")
        return int(raw)

    text = _SPACES.sub(" ", str(raw)).strip().lower()
    text = re.sub(r"\s*шт\.?$", "", text)
    if text in _STOCK_ZERO:
        return 0
    match = _STOCK.match(text)
    if not match:
        raise ParseError(f"некорректный остаток «{raw}»")
    return int(match.group(1))


def parse_sku(raw) -> str:
    if is_blank(raw):
        raise ParseError("пустой артикул")
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))  # Excel хранит числовые артикулы как 12345.0
    return str(raw).strip()


def parse_name(raw) -> str:
    if is_blank(raw):
        raise ParseError("пустое наименование")
    return _SPACES.sub(" ", str(raw)).strip()


def _match_header(row) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for col, cell in enumerate(row):
        if is_blank(cell):
            continue
        text = str(cell).lower().replace("ё", "е")
        for name, pattern in FIELD_PATTERNS.items():
            if name not in mapping and pattern.search(text):
                mapping[name] = col
                break
    return mapping


def detect_columns(df: pd.DataFrame) -> tuple[int, dict[str, int]]:
    """Ищет строку заголовка среди первых строк файла и номера нужных колонок."""
    best_row, best = 0, {}
    for idx in range(min(len(df), HEADER_SCAN_ROWS)):
        mapping = _match_header(df.iloc[idx].tolist())
        if len(mapping) > len(best):
            best_row, best = idx, mapping
            if len(best) == len(FIELD_LABELS):
                break

    missing = [label for key, label in FIELD_LABELS.items() if key not in best]
    if missing:
        raise ParseError(
            "Не найдены колонки: " + ", ".join(missing)
            + ". Проверьте, что в файле есть строка заголовка."
        )
    return best_row, best


def normalize_table(df: pd.DataFrame) -> NormalizeResult:
    header_row, cols = detect_columns(df)
    result = NormalizeResult(header_row=header_row)
    first_seen: dict[str, int] = {}
    parsers = {"sku": parse_sku, "name": parse_name, "price": parse_price, "stock": parse_stock}

    for idx in range(header_row + 1, len(df)):
        row = df.iloc[idx].tolist()
        if all(is_blank(v) for v in row):
            continue
        result.rows_total += 1
        excel_row = idx + 1

        item, problems = {}, []
        for key, parser in parsers.items():
            try:
                item[key] = parser(row[cols[key]])
            except ParseError as exc:
                problems.append(str(exc))

        if not problems and item["sku"] in first_seen:
            problems.append(f"дубль артикула {item['sku']} (первый раз в строке {first_seen[item['sku']]})")

        if problems:
            result.errors.append(RowError(excel_row, "; ".join(problems)))
        else:
            first_seen[item["sku"]] = excel_row
            result.items.append(item)
    return result
