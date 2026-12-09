from datetime import datetime
from zoneinfo import ZoneInfo

from app import services as svc
from app.db import KBEntry
from app.kbstore import kb_store

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))


def cat_id(session, user, name):
    return next(c.id for c in svc.user_categories(session, user) if c.name == name)


def test_correction_is_learned_for_next_time(session):
    u = svc.get_or_create_user(session, 1)
    tx = svc.process_message(session, u, "zzqxv 10k", now=NOW).txs[0]
    assert tx.category == "Other"
    r = svc.change_category(session, u, tx.id, cat_id(session, u, "Toiletry"))
    assert r.learned
    again = svc.process_message(session, u, "zzqxv 12k", now=NOW).txs[0]
    assert again.category == "Toiletry" and again.matched_source == "user_kb" and again.confidence == 1.0


def test_learning_is_per_user(session):
    a, b = svc.get_or_create_user(session, 1), svc.get_or_create_user(session, 2)
    tx = svc.process_message(session, a, "zzqxv 10k", now=NOW).txs[0]
    svc.change_category(session, a, tx.id, cat_id(session, a, "Toiletry"))
    other = svc.process_message(session, b, "zzqxv 10k", now=NOW).txs[0]
    assert other.category == "Other"


def test_revise_back_and_forth(session):
    u = svc.get_or_create_user(session, 1)
    tx = svc.process_message(session, u, "kopi 18k", now=NOW).txs[0]
    svc.change_category(session, u, tx.id, cat_id(session, u, "Groceries"))
    svc.change_category(session, u, tx.id, cat_id(session, u, "Eating Out"))
    assert svc.process_message(session, u, "kopi 20k", now=NOW).txs[0].category == "Eating Out"
    assert session.query(KBEntry).filter_by(source="user", user_id=u.id, keyword="kopi").count() == 1


def test_cannot_touch_other_users_transaction(session):
    a, b = svc.get_or_create_user(session, 1), svc.get_or_create_user(session, 2)
    tx = svc.process_message(session, a, "kfc 25k", now=NOW).txs[0]
    assert svc.change_category(session, b, tx.id, cat_id(session, b, "Health")) is None
    assert svc.delete_transaction(session, b, tx.id) is None


def test_custom_category_never_promoted(session):
    users = [svc.get_or_create_user(session, i) for i in range(1, 5)]
    for u in users:
        tx = svc.process_message(session, u, "zzqxv 10k", now=NOW).txs[0]
        c = svc.add_custom_category(session, u, "Hobi")
        svc.change_category(session, u, tx.id, c.id)
    assert not svc.pending_promotions(session)


def test_promotion_needs_three_distinct_users_then_review(session):
    users = [svc.get_or_create_user(session, i) for i in range(1, 4)]
    for n, u in enumerate(users, 1):
        tx = svc.process_message(session, u, "zzqxv 10k", now=NOW).txs[0]
        svc.change_category(session, u, tx.id, cat_id(session, u, "Health"))
        # satu user mengoreksi berkali-kali tidak boleh dihitung lebih dari satu
        svc.change_category(session, u, tx.id, cat_id(session, u, "Health"))
        assert bool(svc.pending_promotions(session)) == (n >= 3)
    pend = svc.pending_promotions(session)
    assert len(pend) == 1 and pend[0].needs_review and pend[0].active
    # user baru ke-4 langsung diuntungkan
    new = svc.get_or_create_user(session, 99)
    assert svc.process_message(session, new, "zzqxv 5k", now=NOW).txs[0].category == "Health"
    # admin menolak -> hilang dari KB global
    assert svc.review_promotion(session, "zzqxv", approve=False)
    assert svc.process_message(session, new, "zzqxv 5k", now=NOW).txs[0].category == "Other"


def test_promotion_conflicting_with_seed_waits_for_review(session):
    users = [svc.get_or_create_user(session, i) for i in range(1, 4)]
    for u in users:
        tx = svc.process_message(session, u, "kfc 25k", now=NOW).txs[0]
        svc.change_category(session, u, tx.id, cat_id(session, u, "Shopping"))
    pend = svc.pending_promotions(session)
    assert len(pend) == 1 and not pend[0].active           # tidak menimpa seed sebelum direview
    new = svc.get_or_create_user(session, 99)
    assert svc.process_message(session, new, "kfc 25k", now=NOW).txs[0].category == "Eating Out"
    svc.review_promotion(session, "kfc", approve=True)
    assert svc.process_message(session, new, "kfc 25k", now=NOW).txs[0].category == "Shopping"


def test_wipe_user_deletes_everything(session):
    u = svc.get_or_create_user(session, 1)
    tx = svc.process_message(session, u, "kfc 25k", now=NOW).txs[0]
    svc.change_category(session, u, tx.id, cat_id(session, u, "Shopping"))
    uid = u.id
    svc.wipe_user(session, u)
    from app.db import Transaction
    assert session.query(Transaction).filter_by(user_id=uid).count() == 0
    assert session.query(KBEntry).filter_by(user_id=uid).count() == 0
