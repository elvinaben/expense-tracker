"""Drive the real handlers with fake Telegram objects (no network, no token)."""
import asyncio
from types import SimpleNamespace

from app import db, handlers
from app.reports import build_report, week_period
from datetime import date


class FakeBot:
    def __init__(self):
        self.edits, self.sent = [], []

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None):
        self.edits.append((text, reply_markup))

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))

    async def send_chat_action(self, *a, **k):
        pass


class FakeMsg:
    _next = 100

    def __init__(self, bot, uid=1, text=None):
        self.bot = bot
        self.from_user = SimpleNamespace(id=uid, full_name="Vina")
        self.chat = SimpleNamespace(id=uid)
        self.text = text
        FakeMsg._next += 1
        self.message_id = FakeMsg._next
        self.replies = []

    async def answer(self, text, reply_markup=None, **k):
        self.replies.append((text, reply_markup))
        return self


class FakeCb:
    def __init__(self, bot, msg, data, uid=1):
        self.bot, self.message, self.data = bot, msg, data
        self.from_user = SimpleNamespace(id=uid, full_name="Vina")
        self.alerts = []

    async def answer(self, text=None, show_alert=False):
        self.alerts.append(text)


def run(coro):
    return asyncio.run(coro)


def buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


def say(deps, bot, text, uid=1):
    m = FakeMsg(bot, uid, text)
    run(handlers.on_text(m, deps))
    return m


def test_record_two_items_edit_only_buttons(deps):
    bot = FakeBot()
    m = say(deps, bot, "kfc 25k, rinso 50.2k")
    text, markup = m.replies[-1]
    assert "KFC: Rp25.000 → Eating Out" in text and "Rinso: Rp50.200 → Toiletry" in text
    labels = [b.text for b in buttons(markup)]
    assert len(labels) == 2 and all(l.startswith("✏️ Ubah #") for l in labels)
    assert not any("benar" in l.lower() for l in labels)
    assert len(markup.inline_keyboard) == 2  # one row per item


def test_correction_updates_message_and_teaches_kb(deps):
    bot = FakeBot()
    m = say(deps, bot, "kfc 25k, rinso 50.2k")
    markup = m.replies[-1][1]
    ed = FakeCb(bot, m, buttons(markup)[1].callback_data)
    run(handlers.cb_edit(ed, deps))
    picker_text, picker = bot.edits[-1]
    assert "Rinso" in picker_text
    shopping = next(b for b in buttons(picker) if b.text == "Shopping")
    pick = FakeCb(bot, m, shopping.callback_data)
    run(handlers.cb_pick(pick, deps))
    assert "Rinso: Rp50.200 → Shopping" in bot.edits[-1][0]
    assert "Aku ingat" in m.replies[-1][0]
    m2 = say(deps, bot, "rinso 10k")
    assert "→ Shopping" in m2.replies[-1][0]


def test_ambiguous_amount_asks_with_two_buttons(deps):
    bot = FakeBot()
    m = say(deps, bot, "kemarin gudeg 30k, bensin 300, parkir mall 30k")
    text, markup = m.replies[-1]
    assert "bensin 300" in text
    assert [b.text for b in buttons(markup)] == ["Rp300", "Rp300.000"]
    cb = FakeCb(bot, m, buttons(markup)[1].callback_data)
    run(handlers.cb_ambiguous(cb, deps))
    final = m.replies[-1][0]
    assert "Dicatat (kemarin)" in final and "bensin: Rp300.000 → Transport" in final and "gudeg: Rp30.000" in final


def test_missing_amount_is_asked_then_filled(deps):
    bot = FakeBot()
    m = say(deps, bot, "nasi goreng")
    assert "Nominalnya berapa" in m.replies[-1][0]
    m2 = say(deps, bot, "25k")
    assert "nasi goreng: Rp25.000 → Eating Out" in m2.replies[-1][0]


def test_gibberish_is_not_logged(deps):
    bot = FakeBot()
    m = say(deps, bot, "halo apa kabar")
    assert "belum nangkep" in m.replies[-1][0]
    assert db.recent_tx(deps.conn, 1) == []


def test_unknown_item_flagged_uncertain_without_ai(deps):
    bot = FakeBot()
    m = say(deps, bot, "zorblax 12.5k")
    assert "Other ❓" in m.replies[-1][0]


def test_new_custom_category_flow(deps):
    bot = FakeBot()
    m = say(deps, bot, "lakban 12k")
    tx = db.recent_tx(deps.conn, 1)[0]
    run(handlers.cb_new_category(FakeCb(bot, m, f"nc:{tx['id']}"), deps))
    m2 = say(deps, bot, "Rumah Tangga")
    assert "sekarang masuk Rumah Tangga" in m2.replies[-1][0]
    assert "Rumah Tangga" in db.category_names(deps.conn, 1)
    assert "→ Rumah Tangga" in bot.edits[-1][0]


def test_user_cannot_touch_someone_elses_transaction(deps):
    bot = FakeBot()
    m = say(deps, bot, "kfc 25k", uid=1)
    tx = db.recent_tx(deps.conn, 1)[0]
    cb = FakeCb(bot, m, f"ed:{tx['id']}", uid=2)
    run(handlers.cb_edit(cb, deps))
    assert cb.alerts == ["Catatan tidak ditemukan."]


def test_admin_commands_are_admin_only(deps):
    bot = FakeBot()
    stranger = FakeMsg(bot, uid=1, text="/admin_kb zorblax = Shopping")
    run(handlers.admin_kb(stranger, deps))
    assert stranger.replies == []
    admin = FakeMsg(bot, uid=999, text="/admin_kb zorblax = Shopping")
    run(handlers.admin_kb(admin, deps))
    assert "zorblax" in admin.replies[0][0]
    m = say(deps, bot, "zorblax 5k", uid=5)
    assert "→ Shopping" in m.replies[-1][0]


def test_wipe_removes_everything(deps):
    bot = FakeBot()
    m = say(deps, bot, "kfc 25k")
    run(handlers.cb_wipe(FakeCb(bot, m, "wipe:yes"), deps))
    assert db.recent_tx(deps.conn, 1) == []


def _photo_msg(bot):
    async def download(photo, destination):
        destination.write(b"jpeg")
    bot.download = download
    m = FakeMsg(bot, 1)
    m.photo = [SimpleNamespace(file_id="a"), SimpleNamespace(file_id="b")]
    return m


def test_receipt_photo_flow_ocr_then_kb_matching(deps):
    """The model only reads the receipt (no categories); categories come from KB + matching score."""
    from tests.conftest import FakeLlm
    deps.llm = FakeLlm(deps.settings, receipt={
        "is_receipt": True, "merchant": "Indomaret", "date": "2026-12-08", "total": 58900,
        "items": [
            {"description": "Indomie goreng x5", "amount": 17500},
            {"description": "Rinsoo 770g", "amount": 28900},        # typo -> matching score
            {"description": "Zorblax 2 inch", "amount": 12500},     # unknown
        ],
    })
    bot = FakeBot()
    m = _photo_msg(bot)
    run(handlers.on_photo(m, deps))
    text, markup = m.replies[-1]
    assert text.startswith("🧾 Struk Indomaret")
    assert "Indomie goreng x5: Rp17.500 → Groceries" in text
    assert "Rinsoo 770g: Rp28.900 → Toiletry" in text
    assert "Zorblax 2 inch: Rp12.500 → Other ❓" in text
    assert "Total Rp58.900 · cocok dengan struk ✓" in text
    assert len(buttons(markup)) == 3
    assert {t["tx_date"] for t in db.recent_tx(deps.conn, 1)} == {"2026-12-08"}


def test_receipt_total_mismatch_is_flagged(deps):
    from tests.conftest import FakeLlm
    deps.llm = FakeLlm(deps.settings, receipt={"is_receipt": True, "merchant": None, "date": None, "total": 100000,
                                               "items": [{"description": "Kopi", "amount": 18000}]})
    bot = FakeBot()
    m = _photo_msg(bot)
    run(handlers.on_photo(m, deps))
    assert "≠ struk Rp100.000 ⚠️" in m.replies[-1][0]


def test_receipt_quota_exhausted_gives_friendly_message(deps):
    from app.llm import QuotaError
    from tests.conftest import FakeLlm

    class Boom(FakeLlm):
        async def parse_receipt(self, image, media_type):
            raise QuotaError("429 RESOURCE_EXHAUSTED")
    deps.llm = Boom(deps.settings, receipt={})
    bot = FakeBot()
    m = _photo_msg(bot)
    run(handlers.on_photo(m, deps))
    assert "Kuota gratis" in m.replies[-1][0]
    assert db.recent_tx(deps.conn, 1) == []


def test_not_a_receipt(deps):
    from tests.conftest import FakeLlm
    deps.llm = FakeLlm(deps.settings, receipt={"is_receipt": False, "items": []})
    bot = FakeBot()
    m = _photo_msg(bot)
    run(handlers.on_photo(m, deps))
    assert "nggak nemu item" in m.replies[-1][0]


def test_photo_without_key_tells_which_key(deps):
    bot = FakeBot()
    m = FakeMsg(bot, 1)
    m.photo = [SimpleNamespace(file_id="a")]
    run(handlers.on_photo(m, deps))
    assert "GEMINI_API_KEY" in m.replies[-1][0]


def test_start_mentions_receipt_provider_when_enabled(deps):
    from tests.conftest import FakeLlm
    assert "Gemini" not in handlers.start_text(deps)
    deps.llm = FakeLlm(deps.settings, receipt={})
    assert "diproses oleh Google Gemini" in handlers.start_text(deps)


async def _write(destination):
    destination.write(b"jpeg")


def test_report_shape(deps):
    bot = FakeBot()
    say(deps, bot, "kfc 25k, rinso 50.2k, grab 30k")
    from datetime import datetime
    today = datetime.now().date()
    text = build_report(deps.conn, 1, week_period(today))
    assert "Total: Rp105.200" in text and "Terbesar: Rinso Rp50.200" in text
    assert len(text.splitlines()) <= 8
