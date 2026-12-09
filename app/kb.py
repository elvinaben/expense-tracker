"""Knowledge base: global seed/admin/promoted entries (user_id=0) + per-user learned corrections.

Lookup priority (see project spec):
  1. user KB exact           2. user KB: contained word, then matching score (typos, spacing)
  3. global KB: longest specific keyword (rules.yaml), then matching score
  4. caller falls back to the LLM (if configured) or 'Other' flagged uncertain
Matching score >= accept -> confident; suggest..accept -> a flagged suggestion (confidence below the ❓ threshold).
Seed reloads never overwrite admin / promoted / user rows.
"""
from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import yaml

from .db import now_iso
from .matching import Index, top_matches


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


@dataclass
class Hit:
    category: str
    confidence: float
    source: str  # user_kb | global_kb
    key: str = ""  # the KB keyword that matched


def _word_in(key: str, n: str) -> bool:
    return f" {key} " in f" {n} "


def _load_rules(path: Path | None) -> tuple[set[str], set[str], list[str]]:
    if not path or not Path(path).exists():
        return set(), set(), []
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    clean = lambda xs: [norm(x) for x in (xs or []) if norm(x)]
    return set(clean(data.get("weak_keywords"))), set(clean(data.get("ingredients"))), clean(data.get("dish_markers"))


class KnowledgeBase:
    def __init__(self, conn: sqlite3.Connection, rules_path: Path | None = None,
                 accept_score: float = 0.85, suggest_score: float = 0.70):
        self.conn = conn
        self.rules_path = rules_path
        self.accept = accept_score
        self.suggest = suggest_score
        self._index = Index([])
        self._global: dict[str, str] = {}
        self._pairs: list[tuple[str, str]] = []
        self.weak: set[str] = set()
        self.ingredients: set[str] = set()
        self.markers: list[str] = []
        self.reload()

    # ------------------------------------------------------------ cache
    def reload(self) -> int:
        rows = self.conn.execute("SELECT keyword, category FROM kb_entries WHERE user_id=0").fetchall()
        self._global = {r["keyword"]: r["category"] for r in rows}
        self._pairs = sorted(self._global.items(), key=lambda kv: len(kv[0]), reverse=True)
        self._index = Index(self._pairs)
        self.weak, self.ingredients, self.markers = _load_rules(self.rules_path)
        return len(self._global)

    def _global_match(self, n: str) -> Hit | None:
        """Longest keyword wins, except weak (generic) keywords lose to any specific match.
        A raw ingredient plus a dish marker ('ayam woku', 'mie kangkung') means a cooked dish -> Eating Out."""
        matches = [(k, c) for k, c in self._pairs if _word_in(k, n)]
        if not matches:
            return None
        strong = [m for m in matches if m[0] not in self.weak]
        key, cat = (strong or matches)[0]
        if cat == "Groceries" and key in self.ingredients:
            if any(_word_in(m, n) and not _word_in(m, key) for m in self.markers):
                return Hit("Eating Out", 0.85, "global_kb", key)
        return Hit(cat, 0.95, "global_kb", key)

    def _scored_hit(self, index: Index, n: str, source: str) -> Hit | None:
        top = top_matches(index, n, limit=3, min_score=self.suggest - 1e-9)
        if not top or top[0].score < self.suggest:
            return None
        best = top[0]
        # two different categories scoring almost the same -> do not pretend to be sure
        ambiguous = any(t.category != best.category and best.score - t.score < 0.03 for t in top[1:])
        if best.score >= self.accept and not ambiguous:
            return Hit(best.category, min(0.9, best.score), source, best.key)
        return Hit(best.category, min(0.55, best.score * 0.6), source, best.key)  # flagged suggestion

    # ------------------------------------------------------------ seed / admin
    def load_seed(self, csv_path: Path) -> int:
        n = 0
        with open(csv_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                k = norm(row["keyword"])
                if not k:
                    continue
                self.conn.execute(
                    """INSERT INTO kb_entries (keyword, category, kind, source, user_id, count, last_updated)
                       VALUES (?,?,?,'seed',0,1,?)
                       ON CONFLICT(keyword, user_id) DO UPDATE SET
                           category=excluded.category, kind=excluded.kind, last_updated=excluded.last_updated
                       WHERE kb_entries.source='seed'""",
                    (k, row["category"], row.get("kind", ""), now_iso()),
                )
                n += 1
        self.conn.commit()
        self.reload()
        return n

    def add_admin(self, keyword: str, category: str) -> str:
        k = norm(keyword)
        self.conn.execute(
            """INSERT INTO kb_entries (keyword, category, source, user_id, count, needs_review, last_updated)
               VALUES (?,?,'admin',0,1,0,?)
               ON CONFLICT(keyword, user_id) DO UPDATE SET category=excluded.category, source='admin',
                   needs_review=0, last_updated=excluded.last_updated""",
            (k, category, now_iso()),
        )
        self.conn.commit()
        self.reload()
        return k

    def export_csv(self, path: Path) -> int:
        rows = self.conn.execute(
            "SELECT keyword, category, kind, source FROM kb_entries WHERE user_id=0 ORDER BY category, keyword"
        ).fetchall()
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["keyword", "category", "kind", "source"])
            for r in rows:
                w.writerow([r["keyword"], r["category"], r["kind"], r["source"]])
        return len(rows)

    # ------------------------------------------------------------ lookup
    def lookup(self, user_id: int, desc: str) -> Hit | None:
        n = norm(desc)
        if not n:
            return None
        row = self.conn.execute(
            "SELECT category FROM kb_entries WHERE user_id=? AND keyword=?", (user_id, n)
        ).fetchone()
        if row:
            return Hit(row["category"], 0.99, "user_kb")
        urows = self.conn.execute(
            "SELECT keyword, category FROM kb_entries WHERE user_id=? ORDER BY length(keyword) DESC", (user_id,)
        ).fetchall()
        upairs = [(r["keyword"], r["category"]) for r in urows]
        for k, cat in upairs:
            if _word_in(k, n):
                return Hit(cat, 0.9, "user_kb")
        hit = self._scored_hit(Index(upairs), n, "user_kb") if upairs else None
        if hit and hit.confidence >= 0.6:
            return hit
        gh = self._global_match(n)
        sh = self._scored_hit(self._index, n, "global_kb")
        # A typo in a longer phrase ('ayam gorengg') still contains the short word 'ayam'. When the scored match is
        # confident and more specific (a longer keyword), it wins over the short contained word.
        if sh and sh.confidence >= 0.6 and (gh is None or len(sh.key) > len(gh.key)):
            return sh
        return gh or hit or sh

    # ------------------------------------------------------------ learning
    def learn(self, user_id: int, desc: str, category: str, from_category: str | None,
              promotion_threshold: int) -> bool:
        """Save an explicit correction. Returns True when it triggered a promotion to the global KB."""
        k = norm(desc)
        if not k:
            return False
        self.conn.execute(
            """INSERT INTO kb_entries (keyword, category, source, user_id, count, last_updated)
               VALUES (?,?,'user',?,1,?)
               ON CONFLICT(keyword, user_id) DO UPDATE SET
                   count = CASE WHEN kb_entries.category=excluded.category THEN kb_entries.count+1 ELSE 1 END,
                   category = excluded.category, last_updated = excluded.last_updated""",
            (k, category, user_id, now_iso()),
        )
        self.conn.execute(
            "INSERT INTO kb_corrections (user_id, keyword, from_category, to_category, created_at) VALUES (?,?,?,?,?)",
            (user_id, k, from_category, category, now_iso()),
        )
        self.conn.commit()
        return self._maybe_promote(k, category, promotion_threshold)

    def _maybe_promote(self, keyword: str, category: str, threshold: int) -> bool:
        # latest correction per user only, so back-and-forth revisions by one user count once
        n = self.conn.execute(
            """SELECT COUNT(*) FROM kb_corrections c
               WHERE c.keyword=? AND c.to_category=?
                 AND c.id=(SELECT MAX(id) FROM kb_corrections WHERE user_id=c.user_id AND keyword=c.keyword)""",
            (keyword, category),
        ).fetchone()[0]
        if n < threshold:
            return False
        cur = self.conn.execute(
            "SELECT category, source FROM kb_entries WHERE user_id=0 AND keyword=?", (keyword,)
        ).fetchone()
        if cur and (cur["source"] == "admin" or cur["category"] == category):
            return False  # never override an admin decision; nothing to do if already correct
        self.conn.execute(
            """INSERT INTO kb_entries (keyword, category, source, user_id, count, needs_review, last_updated)
               VALUES (?,?,'promoted',0,?,1,?)
               ON CONFLICT(keyword, user_id) DO UPDATE SET category=excluded.category, source='promoted',
                   count=excluded.count, needs_review=1, last_updated=excluded.last_updated""",
            (keyword, category, n, now_iso()),
        )
        self.conn.commit()
        self.reload()
        return True

    # ------------------------------------------------------------ review / user views
    def pending_review(self, limit: int = 10):
        return self.conn.execute(
            "SELECT * FROM kb_entries WHERE user_id=0 AND needs_review=1 ORDER BY last_updated DESC LIMIT ?", (limit,)
        ).fetchall()

    def approve(self, entry_id: int) -> None:
        self.conn.execute("UPDATE kb_entries SET needs_review=0 WHERE id=? AND user_id=0", (entry_id,))
        self.conn.commit()

    def reject(self, entry_id: int) -> None:
        self.conn.execute("DELETE FROM kb_entries WHERE id=? AND user_id=0 AND source='promoted'", (entry_id,))
        self.conn.commit()
        self.reload()

    def user_entries(self, user_id: int, limit: int = 30):
        return self.conn.execute(
            "SELECT * FROM kb_entries WHERE user_id=? ORDER BY last_updated DESC LIMIT ?", (user_id, limit)
        ).fetchall()

    def delete_user_entry(self, user_id: int, entry_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM kb_entries WHERE id=? AND user_id=?", (entry_id, user_id))
        self.conn.commit()
        return cur.rowcount > 0
