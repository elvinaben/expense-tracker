# Catat Duit: bot Telegram pencatat pengeluaran

Bot Telegram yang mencatat pengeluaran dari pesan santai ("kfc 25k, rinso 50.2k") dan foto struk. Jalan 100% lokal di komputermu (long polling, tanpa hosting/webhook).

## Setup (Windows PowerShell)

```powershell
cd C:\Users\IDSP35699\Desktop\expense_tracker
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1        # kalau diblokir: Set-ExecutionPolicy -Scope Process Bypass
pip install -r requirements.txt
copy .env.example .env              # lalu isi .env
python -m app.main
```

Butuh Python 3.10+. Berhenti dengan Ctrl+C.

### Yang perlu diisi di `.env`
| Variabel | Dapat dari |
|---|---|
| `BOT_TOKEN` | Telegram, chat @BotFather, `/newbot` |
| `GEMINI_API_KEY` | aistudio.google.com/apikey (free tier). Dipakai untuk membaca foto struk. Kosong = foto struk nonaktif, selebihnya tetap jalan |
| `ANTHROPIC_API_KEY` | Opsional. Hanya jika `config.yaml` memakai `anthropic` |
| `ADMIN_IDS` | User ID Telegram-mu (chat @userinfobot). Hanya ID ini yang bisa `/admin_*` |

## Cara kerja
1. Pesan diparse (nominal `25k` `50.2k` `1,5jt` `rp25.000`, tanggal `kemarin` `30 nov` `senin lalu`). Nominal ambigu (`bensin 300`) atau hilang: bot bertanya, tidak menebak.
2. **Kategori tanpa LLM**, berurutan: KB pribadi user, lalu KB global (kata kunci paling spesifik menang, aturan di `kb/rules.yaml`), lalu **matching score**. Matching score (`app/matching.py`) mengukur kemiripan teks dengan kata kunci KB, jadi salah ketik dan spasi ("nasi gorng", "pastagigi", "rinsoo 770g") tetap cocok. Skor >= 0,85 dianggap cocok, 0,70 sampai 0,85 jadi tebakan bertanda ❓, di bawah itu masuk `Other ❓`. Semua ini jalan lokal, sekitar 2 ms per item.
3. **Foto struk**: Gemini hanya membaca struk (toko, tanggal, item, total). Kategori tiap item tetap dari alur nomor 2, jadi koreksimu berlaku juga untuk struk. Total item dibandingkan dengan total struk.
4. Balasan berisi daftar item dengan tombol **✏️ Ubah #N** per item. Tidak ada tombol konfirmasi: yang tidak diubah dianggap benar.
5. Koreksi masuk ke KB pribadi user langsung. Jika 3 user berbeda mengoreksi hal yang sama, entri naik ke KB global dengan status *menunggu review* (`/admin_review`).

### Memilih penyedia AI (`config.yaml`)
```yaml
llm:
  text: none        # none | anthropic | gemini   (kategori untuk item yang tidak cocok di KB)
  receipt: gemini   # none | anthropic | gemini   (membaca foto struk)
models:
  gemini: gemini-3.1-flash-lite
```
Nama model Gemini sering berganti. Saat start, bot memeriksa apakah model itu ada untuk key-mu dan menampilkan peringatan beserta daftar model yang tersedia jika tidak.

**Privasi foto struk:** pada free tier, Google dapat memakai data untuk meningkatkan produknya (cek ketentuan terbaru). Pesan `/start` otomatis memberi tahu user bahwa foto struk diproses oleh Google Gemini. Kalau tidak nyaman, set `llm.receipt: none`.

## Perintah
User: `/hariini` `/minggu` (7 hari terakhir) `/bulan` `/hapus` `/kategori [tambah|hapus Nama]` `/kamus` `/hapusdata`
Admin: `/admin_kb kata = Kategori` · `/admin_reload` (muat ulang `kb/kb_seed.csv`) · `/admin_export` (kirim CSV KB global) · `/admin_review`

Belum ada: laporan mingguan otomatis (scheduler), `/budget`, pengaturan `/laporan`. Tabel `report_settings` sudah disiapkan.

Jika struk gagal dibaca atau kuota Gemini habis, bot memberi tahu dan menyarankan mengetik manual.

## Di mana data tersimpan
Satu file SQLite: `data/bot.db`. **Backup = salin file itu.**

| Tabel | Isi |
|---|---|
| `transactions`, `batches` | catatan pengeluaran dan pengelompokan per pesan/struk |
| `kb_entries` | KB. `user_id=0` = global (`source`: seed / admin / promoted), selain itu = kamus pribadi (`user`) |
| `kb_corrections` | riwayat koreksi, dipakai menghitung promosi |
| `categories`, `users`, `report_settings` | kategori default + buatan user, profil, setting laporan |

## Mengubah KB dan setting
- **Tambah cepat**: `/admin_kb sedotan = Shopping` di Telegram (langsung aktif, `source=admin`).
- **Edit massal**: ubah `kb/kb_seed.csv` (atau `kb/build_kb_seed.py` lalu jalankan ulang), kemudian `/admin_reload`. Reload hanya memperbarui baris `seed`; entri `admin`, `promoted`, dan `user` tidak pernah tertimpa.
- **Lihat entri dari Telegram**: `/admin_export` mengirim `kb_export.csv` berisi seluruh KB global.
- **Aturan pencocokan**: `kb/rules.yaml` (dibaca ulang oleh `/admin_reload`).
  - `weak_keywords`: kata umum seperti "langganan", "bayar", "tiket" yang kalah dari kecocokan yang lebih spesifik.
  - `ingredients` + `dish_markers`: bahan mentah ditambah penanda masakan ("ayam woku", "mie kangkung") menjadi Eating Out.
- **Salah kategori yang sering muncul?** Tambahkan ke `tests/test_kb_coverage.py` lalu perbaiki KB atau aturannya.
- **Prompt AI**: edit `prompts/receipt.txt` (dan `prompts/categorize.txt` bila `llm.text` dipakai). Dibaca ulang tiap pemanggilan, tanpa restart.
- **Penyedia AI, model, ambang matching score, ambang ❓, kategori default, zona waktu**: `config.yaml` (restart bot).
- **Rahasia**: `.env` (restart bot).

## Tes
```powershell
python -m pytest -q
```
Tes memakai Telegram dan penyedia AI palsu, jadi tidak butuh token, key, atau internet. Pemanggilan Gemini yang sebenarnya hanya bisa dicoba dengan key aslimu.

## Privasi
Data keuangan bersifat sensitif. Jangan commit `.env` atau `data/`. Pesan `/start` menjelaskan penggunaan data dan opsi `/hapusdata`. Bot tidak menyimpan kredensial bank dan hanya memberi insight pencatatan, bukan saran keuangan.
