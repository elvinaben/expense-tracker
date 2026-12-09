"""KB global di memori + sinkronisasi seed CSV -> tabel kb_entries."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from . import config
from .db import Category, KBEntry
from .kb import Entry, KBIndex, read_seed_csv

log = logging.getLogger(__name__)


class KBStore:
    def __init__(self) -> None:
        self.index = KBIndex()

    def reload(self, session: Session) -> int:
        """Bangun ulang indeks global: seed dulu, lalu promoted aktif (menimpa seed)."""
        rows = (
            session.query(KBEntry)
            .filter(KBEntry.user_id.is_(None), KBEntry.active.is_(True))
            .all()
        )
        rows.sort(key=lambda r: 0 if r.source == "seed" else 1)
        self.index = KBIndex(Entry(r.keyword, r.category, r.kind, "global_kb") for r in rows)
        return len(self.index)


kb_store = KBStore()


def sync_seed(session: Session) -> dict[str, int]:
    """Samakan kb_entries(source='seed') dengan CSV. CSV = sumber kebenaran untuk seed."""
    seed = read_seed_csv(config.SEED_CSV)
    existing = {
        r.keyword: r
        for r in session.query(KBEntry).filter(KBEntry.source == "seed", KBEntry.user_id.is_(None))
    }
    added = updated = removed = 0
    for kw, (cat, kind) in seed.items():
        row = existing.pop(kw, None)
        if row is None:
            session.add(KBEntry(keyword=kw, category=cat, kind=kind or None, source="seed"))
            added += 1
        elif row.category != cat or (row.kind or "") != kind:
            row.category, row.kind = cat, kind or None
            updated += 1
    for row in existing.values():
        session.delete(row)
        removed += 1
    session.flush()
    stats = {"added": added, "updated": updated, "removed": removed, "total": len(seed)}
    log.info("Seed KB sync: %s", stats)
    return stats


def seed_categories(session: Session) -> None:
    have = {c.name for c in session.query(Category).filter(Category.user_id.is_(None))}
    for name in config.DEFAULT_CATEGORIES:
        if name not in have:
            session.add(Category(user_id=None, name=name))
    session.flush()


def bootstrap(session: Session) -> None:
    seed_categories(session)
    sync_seed(session)
    kb_store.reload(session)
