"""Model database (SQLAlchemy 2.0). SQLite untuk MVP; ganti DATABASE_URL untuk Postgres."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String,
                        UniqueConstraint, create_engine)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    tz: Mapped[str] = mapped_column(String(40), default=config.DEFAULT_TZ)
    lang: Mapped[str] = mapped_column(String(2), default="id")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Category(Base):
    """user_id NULL = kategori bawaan; terisi = kategori custom milik user."""
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(40))
    __table_args__ = (UniqueConstraint("user_id", "name"),)


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    batch: Mapped[str] = mapped_column(String(16), index=True)      # satu pesan = satu batch
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="IDR")
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(200))
    key: Mapped[str] = mapped_column(String(200), default="")      # kunci KB ternormalisasi
    tx_date: Mapped[date] = mapped_column(Date, index=True)
    type: Mapped[str] = mapped_column(String(10), default="expense")  # expense | income
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    matched_source: Mapped[str] = mapped_column(String(12), default="fallback")  # user_kb|global_kb|fallback
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class KBEntry(Base):
    """source: seed | promoted (global, user_id NULL) | user (per user)."""
    __tablename__ = "kb_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    keyword: Mapped[str] = mapped_column(String(200), index=True)
    category: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str | None] = mapped_column(String(12), nullable=True)
    source: Mapped[str] = mapped_column(String(10), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    count: Mapped[int] = mapped_column(Integer, default=1)            # jumlah koreksi eksplisit
    confirm_count: Mapped[int] = mapped_column(Integer, default=0)    # sinyal lemah ("Sudah benar")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    last_updated: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class KBCorrection(Base):
    __tablename__ = "kb_corrections"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    keyword: Mapped[str] = mapped_column(String(200))
    old_category: Mapped[str] = mapped_column(String(40))
    new_category: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReportSetting(Base):
    __tablename__ = "report_settings"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weekday: Mapped[int] = mapped_column(Integer, default=0)   # 0 = Senin
    hour: Mapped[int] = mapped_column(Integer, default=8)
    minute: Mapped[int] = mapped_column(Integer, default=0)
    last_sent_on: Mapped[date | None] = mapped_column(Date, nullable=True)


# ------------------------------------------------------------------ engine

_engine = None
_Session = None


def init_engine(url: str | None = None):
    global _engine, _Session
    url = url or config.DATABASE_URL
    kwargs = {}
    if url.startswith("sqlite"):
        if ":memory:" in url or url == "sqlite://":
            kwargs = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
        else:
            from pathlib import Path
            Path(url.replace("sqlite:///", "", 1)).parent.mkdir(parents=True, exist_ok=True)
    _engine = create_engine(url, **kwargs)
    _Session = sessionmaker(_engine, expire_on_commit=False)
    Base.metadata.create_all(_engine)
    return _engine


@contextmanager
def session_scope():
    if _Session is None:
        init_engine()
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
