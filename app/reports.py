"""Period reports for /minggu and /bulan. (Automatic weekly sending is intentionally not wired yet.)"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from .formatting import rp
from .parser import MNAME


@dataclass
class Period:
    title: str
    start: date
    end: date
    prev_start: date
    prev_end: date


def week_period(today: date) -> Period:
    """Last 7 days including today vs the 7 days before."""
    start = today - timedelta(days=6)
    return Period("7 hari terakhir", start, today, start - timedelta(days=7), start - timedelta(days=1))


def month_period(today: date) -> Period:
    start = today.replace(day=1)
    pm_last = start - timedelta(days=1)
    pm_start = pm_last.replace(day=1)
    pm_end = pm_start.replace(day=min(today.day, calendar.monthrange(pm_start.year, pm_start.month)[1]))
    return Period(f"{MNAME[today.month - 1]} {today.year}", start, today, pm_start, pm_end)


def _by_category(conn, user_id: int, start: date, end: date) -> dict[str, int]:
    rows = conn.execute(
        """SELECT category, SUM(amount) AS s FROM transactions
           WHERE user_id=? AND type='expense' AND deleted=0 AND tx_date BETWEEN ? AND ?
           GROUP BY category ORDER BY s DESC""",
        (user_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    return {r["category"]: r["s"] for r in rows}


def build_report(conn, user_id: int, p: Period, detail: bool = False) -> str:
    cur = _by_category(conn, user_id, p.start, p.end)
    total = sum(cur.values())
    head = f"📊 {p.title} ({p.start.day} {MNAME[p.start.month - 1]}–{p.end.day} {MNAME[p.end.month - 1]})"
    if total == 0:
        return head + "\nBelum ada pengeluaran tercatat di periode ini."
    prev = _by_category(conn, user_id, p.prev_start, p.prev_end)
    prev_total = sum(prev.values())
    if prev_total:
        pct = round((total - prev_total) / prev_total * 100)
        cmp_ = f" ({'↑' if pct > 0 else '↓' if pct < 0 else '='} {abs(pct)}% dari periode lalu)"
    else:
        cmp_ = ""
    lines = [head, f"Total: {rp(total)}{cmp_}"]
    cats = list(cur.items())
    for i, (c, s) in enumerate(cats if detail else cats[:3], 1):
        lines.append(f"{i}. {c} {rp(s)} ({round(s / total * 100)}%)")
    if detail:
        return "\n".join(lines)
    big = conn.execute(
        """SELECT description, amount FROM transactions
           WHERE user_id=? AND type='expense' AND deleted=0 AND tx_date BETWEEN ? AND ?
           ORDER BY amount DESC LIMIT 1""",
        (user_id, p.start.isoformat(), p.end.isoformat()),
    ).fetchone()
    lines.append(f"Terbesar: {big['description']} {rp(big['amount'])}")
    lines.append("Catatan: " + _observation(cur, prev, total))
    return "\n".join(lines)


def _observation(cur: dict[str, int], prev: dict[str, int], total: int) -> str:
    """One neutral, non-judgmental observation."""
    top, top_s = next(iter(cur.items()))
    if prev:
        deltas = {c: cur.get(c, 0) - prev.get(c, 0) for c in set(cur) | set(prev)}
        c, d = max(deltas.items(), key=lambda kv: abs(kv[1]))
        if abs(d) >= max(50_000, total * 0.1):
            return f"Perubahan terbesar ada di {c} ({'naik' if d > 0 else 'turun'} {rp(abs(d))})."
    if top_s / total >= 0.4:
        return f"{top} jadi porsi terbesar ({round(top_s / total * 100)}%)."
    return "Pengeluaranmu cukup merata di beberapa kategori."
