from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import services as svc
from app.reports import build_weekly, last_full_week

TZ = ZoneInfo("Asia/Jakarta")


def add(session, u, text, day):
    svc.process_message(session, u, text, now=datetime(day.year, day.month, day.day, 12, tzinfo=TZ))


def test_last_full_week():
    assert last_full_week(date(2026, 12, 14)) == (date(2026, 12, 7), date(2026, 12, 13))   # Senin -> minggu sebelumnya
    assert last_full_week(date(2026, 12, 9)) == (date(2026, 11, 30), date(2026, 12, 6))


def test_weekly_report_max_8_lines_and_content(session):
    u = svc.get_or_create_user(session, 1)
    add(session, u, "kfc 100k, rinso 50k, grab 40k, nonton 30k", date(2026, 11, 24))      # minggu sebelumnya
    add(session, u, "kfc 200k, rinso 50k, grab 40k, nonton 30k, nasi padang 85k", date(2026, 12, 3))
    start, end = last_full_week(date(2026, 12, 7))
    text, has_data = build_weekly(session, u, start, end)
    lines = text.splitlines()
    assert has_data and len(lines) <= 8
    assert "Total: Rp405.000" in text and "↑" in text and "Terbesar:" in text and "💡" in text


def test_empty_week_sends_nudge(session):
    u = svc.get_or_create_user(session, 1)
    text, has_data = build_weekly(session, u, date(2026, 12, 1), date(2026, 12, 6))
    assert not has_data and "Belum ada" in text


def test_report_args():
    assert svc.parse_report_args(["jumat", "07:30"]) == {"weekday": 4, "hour": 7, "minute": 30, "enabled": True}
    assert svc.parse_report_args(["off"]) == {"enabled": False}
    assert svc.parse_report_args(["25:00"]) is None
    assert svc.parse_report_args(["abc"]) is None
