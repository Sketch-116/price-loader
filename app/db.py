"""Схема базы данных. Цены хранятся в копейках (целым числом), чтобы не терять точность."""

from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Upload(Base):
    """Одна загрузка файла: кто, когда, сколько строк принято и отклонено."""

    __tablename__ = "uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    supplier: Mapped[str] = mapped_column(String(100), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    rows_total: Mapped[int] = mapped_column(Integer)
    rows_ok: Mapped[int] = mapped_column(Integer)
    rows_error: Mapped[int] = mapped_column(Integer)


class UploadError(Base):
    """Строка файла, которую не удалось принять, и причина."""

    __tablename__ = "upload_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"), index=True)
    row: Mapped[int] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)


class Item(Base):
    """Актуальная позиция прайса. Новая загрузка поставщика заменяет все его позиции."""

    __tablename__ = "items"
    __table_args__ = (UniqueConstraint("supplier", "sku", name="uq_items_supplier_sku"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    supplier: Mapped[str] = mapped_column(String(100), index=True)
    sku: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(Text)
    # Наименование в нижнем регистре для поиска: SQLite lower() не понимает кириллицу
    name_search: Mapped[str] = mapped_column(Text)
    price_cents: Mapped[int] = mapped_column(BigInteger)
    stock: Mapped[int] = mapped_column(Integer)
    upload_id: Mapped[int] = mapped_column(ForeignKey("uploads.id"))


def make_engine(url: str):
    return create_engine(url, pool_pre_ping=True)
