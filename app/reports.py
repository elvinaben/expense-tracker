"""Laporan mingguan: maksimal 8 baris, nada netral (bukan menghakimi)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from .db import ReportSetting, User
from .formatting import pct, range_label as _range_label, rupiah, short_date
from .services import Summary, summarize, week_bounds


def last_full_week(today: date) -> tuple[date, date]:
    """Senin-Minggu terakhir yang sudah selesai relatif terhadap 'today'."""
    this_monday, _ = week_bounds(today)
    start = this_monday - timedelta(days=7)
    return start, start + timedelta(days=6)


def _observation(cur: Summary, prev: Summary) -> str:
    cur_c, prev_c = dict(cur.by_category), dict(prev.by_category)
    best = None
    for cat, amt in cur_c.items():
        delta = amt - prev_c.get(cat, 0)
        base = prev_c.get(cat, 0)
        if abs(delta) >= 20_000 and base and abs(delta) / base >= 0.2:
            if best is None or abs(delta) > abs(best[1]):
                best = (cat, delta)
    if best:
        cat, delta = best
        return f"{cat} {'naik' if delta > 0 else 'turun'} {rupiah(abs(delta))} dibanding minggu lalu."
    if cur.by_category and pct(cur.by_category[0][1], cur.expense_total) >= 50:
        cat, amt = cur.by_category[0]
        return f"{cat} jadi porsi terbesar, {pct(amt, cur.expense_total)}% dari total."
    if cur.expense_total and pct(cur.weekend_total, cur.expense_total) >= 50:
        return "Lebih dari separuh pengeluaran terjadi di akhir pekan."
    return f"Kamu mencatat di {cur.days_logged} dari 7 hari minggu ini."


def build_weekly(session: Session, user: User, start: date, end: date) -> tuple[str, bool]:
    """-> (teks laporan, ada_data)"""
    cur = summarize(session, user, start, end)
    label = _range_label(start, end)
    if cur.expense_total == 0:
        return (f"📊 Laporan {label}\nBelum ada pengeluaran yang tercatat minggu ini.\n"
                "Kirim aja pengeluaran hari ini, misalnya: kopi 18k"), False
    prev = summarize(session, user, start - timedelta(days=7), end - timedelta(days=7))

    if prev.expense_total:
        change = round((cur.expense_total - prev.expense_total) * 100 / prev.expense_total)
        arrow = "↑" if change > 0 else "↓" if change < 0 else "→"
        compare = f" ({arrow}{abs(change)}% dari minggu lalu)"
    else:
        compare = " (minggu lalu belum ada catatan)"

    lines = [f"📊 Laporan {label}", f"Total: {rupiah(cur.expense_total)}{compare}"]
    for i, (cat, amt) in enumerate(cur.by_category[:3], 1):
        lines.append(f"{i}. {cat}: {rupiah(amt)} ({pct(amt, cur.expense_total)}%)")
    b = cur.biggest
    lines.append(f"Terbesar: {b.description} {rupiah(b.amount)} ({short_date(b.tx_date)})")
    lines.append(f"💡 {_observation(cur, prev)}")
    return "\n".join(lines), True




@dataclass
class DueReport:
    user_id: int
    telegram_id: int
    text: str
    has_data: bool
    week_start: date
    local_day: date


def collect_due_reports(session: Session, now_utc: datetime) -> list[DueReport]:
    """Cari user yang laporannya jatuh tempo (hari + jam lokal sudah lewat, belum terkirim hari ini)."""
    due: list[DueReport] = []
    rows = (session.query(ReportSetting, User)
            .join(User, User.id == ReportSetting.user_id)
            .filter(ReportSetting.enabled.is_(True)).all())
    for rs, user in rows:
        local = now_utc.astimezone(ZoneInfo(user.tz))
        if local.weekday() != rs.weekday or (local.hour, local.minute) < (rs.hour, rs.minute):
            continue
        if rs.last_sent_on == local.date():
            continue
        start, end = last_full_week(local.date())
        text, has_data = build_weekly(session, user, start, end)
        due.append(DueReport(user.id, user.telegram_id, text, has_data, start, local.date()))
    return due


def mark_report_sent(session: Session, user_id: int, day: date) -> None:
    rs = session.get(ReportSetting, user_id)
    if rs:
        rs.last_sent_on = day
