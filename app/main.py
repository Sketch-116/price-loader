"""Веб-сервис загрузки прайсов поставщиков."""

import io
import logging
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import openpyxl
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.db import Base, Item, Upload, UploadError, make_engine
from app.normalize import ParseError, normalize_table
from app.reader import read_table

log = logging.getLogger("price_loader")

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
SUPPLIER_MAX_LEN = 100
ITEMS_PAGE_LIMIT = 500
ERRORS_PAGE_LIMIT = 500


def cents_to_str(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def money_ru(cents: int) -> str:
    """Цена для показа: «1 234,50» с узким неразрывным пробелом между разрядами."""
    whole = f"{cents // 100:,}".replace(",", "\u202f")
    return f"{whole},{cents % 100:02d}"


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def looks_like_wrong_encoding(text: str) -> bool:
    """Поле формы пришло не в UTF-8 (например, cp1251 от curl в Windows).

    Starlette в таком случае молча декодирует байты как latin-1, и кириллица превращается
    в символы U+00C0..U+00FF («Ëþòèêîâ»). Одиночная «é» в обычном тексте признаком не считается.
    """
    letters = [c for c in text if c.isalpha()]
    high = sum(1 for c in letters if "À" <= c <= "ÿ")
    return high >= 2 and high * 2 > len(letters)


def create_app(database_url: str, max_upload_bytes: int = 10 * 1024 * 1024) -> FastAPI:
    engine = make_engine(database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        Base.metadata.create_all(engine)
        yield

    app = FastAPI(title="Загрузчик прайсов", lifespan=lifespan)
    app.state.engine = engine
    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True)
    env.filters["money"] = money_ru
    templates = Jinja2Templates(env=env)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def items_query(q: str | None, supplier: str | None, limit: int | None):
        stmt = select(Item).order_by(Item.supplier, Item.sku)
        if supplier:
            stmt = stmt.where(Item.supplier == supplier)
        if q and q.strip():
            needle = f"%{_escape_like(q.strip().lower())}%"
            stmt = stmt.where(
                Item.name_search.like(needle, escape="\\") | func.lower(Item.sku).like(needle, escape="\\")
            )
        if limit:
            stmt = stmt.limit(limit)
        return stmt

    def suppliers(s: Session) -> list[str]:
        return list(s.scalars(select(Item.supplier).distinct().order_by(Item.supplier)))

    def render_index(request: Request, error: str | None = None, status_code: int = 200):
        with Session(engine) as s:
            uploads = s.scalars(select(Upload).order_by(Upload.id.desc()).limit(20)).all()
            known = suppliers(s)
        return templates.TemplateResponse(
            request,
            "index.html",
            {"uploads": uploads, "suppliers": known, "error": error,
             "max_upload_mb": f"{max_upload_bytes / 1024 / 1024:g}"},
            status_code=status_code,
        )

    @app.get("/health")
    def health():
        with engine.connect() as conn:
            conn.execute(select(1))
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return render_index(request)

    @app.post("/upload")
    def upload(request: Request, supplier: str = Form(""), file: UploadFile = File(...)):
        supplier = " ".join(supplier.split())
        if not supplier:
            return render_index(request, "Укажите поставщика.", 400)
        if looks_like_wrong_encoding(supplier):
            log.warning("upload rejected: supplier not in UTF-8: %r", supplier)
            return render_index(request, "Название поставщика пришло не в кодировке UTF-8.", 400)
        if len(supplier) > SUPPLIER_MAX_LEN:
            return render_index(request, f"Название поставщика длиннее {SUPPLIER_MAX_LEN} символов.", 400)

        content = file.file.read(max_upload_bytes + 1)
        if len(content) > max_upload_bytes:
            limit_mb = max_upload_bytes / 1024 / 1024
            return render_index(request, f"Файл больше {limit_mb:.1f} МБ.", 413)

        filename = (file.filename or "")[:255]
        try:
            result = normalize_table(read_table(content, filename))
        except ParseError as exc:
            log.warning("upload rejected supplier=%r file=%r: %s", supplier, filename, exc)
            return render_index(request, f"Файл «{filename}» не принят. {exc}", 400)

        # Замена позиций поставщика в одной транзакции: при сбое остаются старые данные
        with Session(engine) as s, s.begin():
            up = Upload(
                supplier=supplier,
                filename=filename,
                rows_total=result.rows_total,
                rows_ok=len(result.items),
                rows_error=len(result.errors),
            )
            s.add(up)
            s.flush()
            s.execute(delete(Item).where(Item.supplier == supplier))
            if result.items:
                s.execute(
                    insert(Item),
                    [
                        {
                            "supplier": supplier,
                            "sku": it["sku"],
                            "name": it["name"],
                            "name_search": it["name"].lower(),
                            "price_cents": int(it["price"] * 100),
                            "stock": it["stock"],
                            "upload_id": up.id,
                        }
                        for it in result.items
                    ],
                )
            if result.errors:
                s.execute(
                    insert(UploadError),
                    [{"upload_id": up.id, "row": e.row, "message": e.message} for e in result.errors],
                )
            upload_id = up.id

        log.info(
            "upload ok id=%s supplier=%r file=%r ok=%d errors=%d",
            upload_id, supplier, filename, len(result.items), len(result.errors),
        )
        return RedirectResponse(f"/uploads/{upload_id}", status_code=303)

    @app.get("/uploads/{upload_id}", response_class=HTMLResponse)
    def upload_report(request: Request, upload_id: int):
        with Session(engine) as s:
            up = s.get(Upload, upload_id)
            if up is None:
                raise HTTPException(404, "Загрузка не найдена")
            errors = s.scalars(
                select(UploadError)
                .where(UploadError.upload_id == upload_id)
                .order_by(UploadError.row)
                .limit(ERRORS_PAGE_LIMIT)
            ).all()
        return templates.TemplateResponse(
            request, "upload.html", {"up": up, "errors": errors, "errors_limit": ERRORS_PAGE_LIMIT}
        )

    @app.get("/items", response_class=HTMLResponse)
    def items_page(request: Request, q: str | None = None, supplier: str | None = None):
        with Session(engine) as s:
            items = s.scalars(items_query(q, supplier, ITEMS_PAGE_LIMIT)).all()
            total = s.scalar(select(func.count()).select_from(items_query(q, supplier, None).subquery()))
            known = suppliers(s)
        return templates.TemplateResponse(
            request,
            "items.html",
            {"items": items, "total": total, "q": q or "", "supplier": supplier or "",
             "suppliers": known, "limit": ITEMS_PAGE_LIMIT},
        )

    @app.get("/api/items")
    def api_items(q: str | None = None, supplier: str | None = None, limit: int = 1000):
        limit = max(1, min(limit, 10000))
        with Session(engine) as s:
            items = s.scalars(items_query(q, supplier, limit)).all()
        return [
            {"supplier": i.supplier, "sku": i.sku, "name": i.name,
             "price": cents_to_str(i.price_cents), "stock": i.stock}
            for i in items
        ]

    @app.get("/items/export.xlsx")
    def export_xlsx(q: str | None = None, supplier: str | None = None):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Прайс"
        ws.append(["Поставщик", "Артикул", "Наименование", "Цена", "Остаток"])
        with Session(engine) as s:
            for i in s.scalars(items_query(q, supplier, None)):
                ws.append([i.supplier, i.sku, i.name, float(Decimal(i.price_cents) / 100), i.stock])
                for cell in ws[ws.max_row][:3]:
                    # Текст из файла поставщика не должен стать формулой Excel
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.data_type = "s"
                ws.cell(ws.max_row, 4).number_format = "0.00"
        for col, width in zip("ABCDE", (20, 18, 60, 12, 10)):
            ws.column_dimensions[col].width = width
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="price.xlsx"'},
        )

    return app


def app_from_env() -> FastAPI:
    """Точка входа для uvicorn --factory: настройки берутся из переменных окружения."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    max_mb = float(os.environ.get("MAX_UPLOAD_MB", "10"))
    return create_app(os.environ["DATABASE_URL"], max_upload_bytes=int(max_mb * 1024 * 1024))
