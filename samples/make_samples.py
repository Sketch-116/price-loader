"""Генерирует примеры прайсов с типичными проблемами реальных файлов поставщиков."""

from pathlib import Path

import openpyxl

HERE = Path(__file__).parent

# CSV в Windows-1251 с шапкой над таблицей, как сохраняет Excel в русской Windows
romashka = (
    "Прайс-лист ООО «Ромашка»\n"
    "Действует с 01.12.2026\n"
    "\n"
    "Артикул;Наименование товара;Цена, руб.;Остаток\n"
    "00123;Кабель USB-C 1м;1 234,50;15\n"
    "A-77;Зарядное устройство 20W;990;>10\n"
    "A-78;Чехол для iPhone 15;450 руб.;нет\n"  # знака ₽ в cp1251 нет
    ";Товар без артикула;100;1\n"
    "B-1;Наушники TWS;договорная;3\n"
    "00123;Кабель USB-C 1м (дубль);1200;2\n"
    "C-5;Power bank 10000;1,234;5\n"
)
(HERE / "romashka.csv").write_bytes(romashka.encode("cp1251"))

# XLSX: другие названия колонок, другой порядок, числа как числа
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Прайс"
ws.append(["Поставщик: ИП Лютиков"])
ws.append([])
ws.append(["Кол-во", "Код товара", "Номенклатура", "Оптовая цена"])
ws.append([25, 1001, "Лампа LED E27 10W", 89.9])
ws.append([0, 1002, "Лампа LED E14 7W", 74.5])
ws.append(["более 100", "1003", "Удлинитель 3м", "1.299,00"])
ws.append([5, 1004, "Розетка накладная", -10])
ws.append([2.5, 1005, "Выключатель", 150])
wb.save(HERE / "lyutikov.xlsx")

print("ok:", *(p.name for p in HERE.iterdir() if p.suffix in {".csv", ".xlsx"}))
