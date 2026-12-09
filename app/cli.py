"""Coba kategorisasi di terminal tanpa Telegram: python -m app.cli
Ketik pesan seperti di chat. Perintah: 'ubah N Kategori' (koreksi item ke-N dari pesan terakhir), 'keluar'."""
from __future__ import annotations

from . import db, kbstore, services as svc
from .render import render_summary


def main() -> None:
    db.init_engine("sqlite://")        # database sementara di memori
    with db.session_scope() as s:
        kbstore.bootstrap(s)
        user = svc.get_or_create_user(s, 1)
        last: list = []
        print("Ketik pesan (mis. 'kemarin kfc 25k, rinso 50.2k'). 'ubah 2 Shopping' untuk koreksi, 'keluar' untuk selesai.\n")
        while True:
            try:
                text = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not text:
                continue
            if text.lower() in ("keluar", "exit", "quit"):
                break
            if text.lower().startswith("ubah "):
                parts = text.split(maxsplit=2)
                try:
                    tx = last[int(parts[1]) - 1]
                    cat = next(c for c in svc.user_categories(s, user) if c.name.lower() == parts[2].lower())
                except (IndexError, ValueError, StopIteration):
                    print("  format: ubah <nomor> <nama kategori>")
                    continue
                svc.change_category(s, user, tx.id, cat.id)
                print(f"  oke, '{tx.key}' sekarang selalu masuk {cat.name} (untuk user ini)\n")
                continue
            res = svc.process_message(s, user, text)
            last = res.txs
            if res.txs:
                print(render_summary(res.txs, svc.user_today(user), user.lang))
                for t in res.txs:
                    print(f"   [{t.matched_source}, confidence {t.confidence:.2f}, key='{t.key}']")
            for it in res.clarify:
                print(f"  ? nominal untuk '{it.description}' belum jelas, bot akan bertanya")
            if res.unknown:
                print("  (tidak ada nominal / bukan pengeluaran)")
            print()


if __name__ == "__main__":
    main()
