# Telegram Expense Tracker Bot (MVP)

Catat pengeluaran lewat chat Telegram: `kfc 25k, rinso 50.2k` -> dicatat, dikategorikan, bisa dikoreksi lewat tombol,
bot belajar dari koreksi, dan kirim laporan mingguan otomatis. Tanpa LLM (kategorisasi = KB + pencocokan teks).

## Jalankan di lokal (Windows PowerShell)

```powershell
cd expense-bot
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

pytest                      # semua tes harus hijau
python -m app.cli           # coba kategorisasi di terminal, tanpa Telegram

copy .env.example .env      # lalu isi TELEGRAM_BOT_TOKEN (dari @BotFather) di .env
python main.py              # jalankan bot, lalu chat ke botmu di Telegram
```

Kalau PowerShell menolak `activate`: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Struktur

| File | Isi |
|---|---|
| `app/amounts.py` | parser nominal (25k, 50.2k, 1,5jt, rp25.000). Tidak pernah menebak |
| `app/dates.py`, `app/parser.py` | tanggal (kemarin, senin lalu, 5 des, ...) dan pemecahan multi-item |
| `app/kb.py`, `app/kbstore.py` | KB: user exact/fuzzy -> global exact/fuzzy -> frasa terpanjang -> Other ❓ |
| `app/services.py` | logika bisnis: catat, koreksi + belajar, promosi KB (3 user), ringkasan |
| `app/reports.py` | laporan mingguan (maks 8 baris) + penentu siapa yang jatuh tempo |
| `app/bot.py` | handler Telegram, tombol, scheduler (cek tiap 5 menit) |
| `data/kb_seed.csv` | KB global. Edit lalu restart: otomatis disinkronkan |
| `app/receipt_ocr.py`, `receipt_parser.py`, `receipts.py`, `bot_receipt.py` | foto struk: OCR, parsing, draf + prorate pajak, tombol Telegram |
| `tests/` | 159 tes, termasuk semua contoh dari spesifikasi dan OCR sungguhan |

## Aturan penting
- Tanggal di awal pesan berlaku untuk semua item sesudahnya; di akhir/tengah hanya untuk segmennya.
- Nominal tidak jelas ("kopi 18", "1.500k") -> bot bertanya, tidak menebak.
- Item tidak dikenal -> `Other` + ❓. Satu koreksi, dan item itu selalu benar untuk user tersebut.
- Koreksi naik ke KB global hanya setelah 3 user berbeda, selalu menunggu review admin (`/kbreview`).

## Belum ada (sengaja, di luar MVP)
/budget, edit nominal (hapus lalu catat ulang), refund/split bill, web dashboard.


## Foto struk (OCR lokal, tanpa API)

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-ocr.txt     # sekali saja (~100 MB termasuk model OCR)
.venv\Scripts\python.exe -m app.receipt_cli foto_struk.jpg            # coba tanpa Telegram
```

Alur di Telegram: kirim foto struk -> bot membaca item, mengkategorikan (KB yang sama dengan chat teks),
menulis PPN/PB1/Service/Diskon apa adanya di bagian bawah -> kamu bisa ubah kategori, nominal, hapus item,
atau ubah baris pajak -> tekan **OK, simpan** -> baru pajak/diskon dibagi proporsional ke tiap item dan dicatat.

- Pajak ditandai "sudah termasuk" otomatis kalau struk menulisnya, atau kalau total struk = jumlah item (mis. struk Indomaret).
- Baris pajak yang tidak terbaca OCR bisa ditambahkan lewat tombol selisih total.
- Draf struk disimpan di memori (bukan database) dan hilang kalau bot di-restart sebelum kamu menekan OK. Foto tidak pernah disimpan.
- Struk panjang: kirim sebagai **File** (bukan Foto) supaya tidak diperkecil Telegram.
- Bot yang sedang membaca struk (1-3 detik) menunda pesan user lain sebentar. Cukup untuk puluhan user; setelah itu perlu worker terpisah.
