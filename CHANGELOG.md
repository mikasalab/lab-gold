# Changelog

Format mengikuti [Keep a Changelog](https://keepachangelog.com/id/1.1.0/). Versi memakai Semantic Versioning.

## [0.1.3] - 2026-12-15

Temuan dari laporan 15 Des (aturan v0.2): 5 sinyal terkirim dalam 7 hari (8 hasil sejak 3 Des, rata-rata +0.54R, interval keyakinan masih sangat lebar), 79% usulan arah AI
(19 dari 24) ditolak validator, 50 dari 62 WAIT berconfidence 4, sinyal bayangan 0, dan alasan penolakan di laporan tidak terkelompok karena teksnya memuat angka.
Tujuan versi ini: mengukur dengan benar dulu (laporan, data jarak TP, putar ulang), memberi AI informasi yang lebih baik, dan tidak mengubah validator atau ambang.

### Diubah
- Prompt AI (aturan v0.3): confidence 4-5 yang angkanya bisa dirumuskan ditulis sebagai LONG/SHORT (LIMIT bila menunggu retest) sehingga tercatat sebagai sinyal bayangan; WAIT hanya
  bila tidak ada peluang yang bisa dirumuskan; urutan JSON: analisa dan faktor lebih dulu, angka harga belakangan; informasi hierarki level (swing H1/H4, PDH/PDL, sesi lebih kuat daripada swing M15 dan angka bulat; bukan aturan).
- `VERSION_RULES` menjadi `v0.3`. Laporan kini memisahkan hasil per versi aturan.
- Tabel angka untuk AI: level dibagi "utama" (kemarin, swing H1/H4, sesi selesai) dan "minor" (angka bulat, sesi berjalan), jarak dalam dolar, ATR M15, dan ATR H1; level berharga sama digabung;
  baris range hari ini dibanding ADR10 (dari candle H1 di cache, tanpa kredit tambahan); sisa waktu sampai batas sinyal baru.
- Pelacak: untung terjauh (MFE) tidak lagi menghitung candle yang menyentuh SL, dan candle isi order LIMIT hanya dihitung sampai close. Hasil R sinyal tidak berubah.
- Laporan: alasan penolakan dikelompokkan tanpa angka; menampilkan berapa usulan AI yang lolos validator dan berapa yang ditolak hanya karena RR rendah.
- Rantai model AI: model yang sama (mis. utama dan cadangan diisi sama) tidak dipanggil dua kali.
- Laporan yang panjang dipecah otomatis menjadi beberapa pesan (batas Telegram 4096 karakter).
- Keputusan di database kini menyimpan `atr_m15` (dipakai untuk putar ulang).

### Ditambahkan
- Pemantauan pasca-TP: setelah TP kena, harga tetap dipantau (maks 48 candle M15) sampai menyentuh SL, tanpa mengubah hasil sinyal. Dipakai untuk laporan "Jarak TP":
  persentase sinyal yang pernah untung >= 1R/1.5R/2R/3R dan simulasi rata-rata R andai TP dipasang di sana (terkirim + bayangan).
- Laporan: ringkasan per versi aturan dengan interval keyakinan 95% kasar, dan R per minggu (jumlah minggu selesai yang tidak negatif).
- Mode workflow `replay` (`python -m labgold --replay`): memutar ulang usulan yang ditolak validator dengan candle M15 dari Twelve Data (1 permintaan, tanpa menulis database);
  hasil dikirim ke bot alert, dipisah "hanya RR rendah" dan "alasan lain".
- Laporan "Jarak TP": simulasi dibandingkan dengan hasil aktual pada sinyal yang sama (sinyal lama tanpa data pasca-TP dilewati untuk TP yang lebih jauh, sehingga angka simulasi sendirian bisa menyesatkan).
- Tes baru untuk semua hal di atas (50 tes).

## [0.1.2] - 2026-12-03

Temuan: 7 hari pertama = 81 WAIT, 0 sinyal, 0 sinyal bayangan, semua WAIT berconfidence 7, alasan selalu "belum ada konfirmasi",
dan analisa hanya mempertimbangkan arah LONG. Penyebab utama ada di prompt (WAIT diposisikan sebagai pilihan paling aman),
bukan di validator atau data.

### Diubah
- Prompt AI (aturan v0.2): hapus "WAIT sering paling benar", "kehilangan peluang lebih murah", dan "jawaban 'tidak' = WAIT"; LONG/SHORT setara,
  AI bebas memilih gaya setup, dijelaskan bahwa sinyal berconfidence rendah hanya dicatat (bukan dikirim) sehingga tidak perlu menghindar dengan WAIT.
  Confidence kini berarti kualitas peluang terbaik (juga untuk WAIT). `jebakan_terdeteksi` boleh kosong.
- `VERSION_RULES` menjadi `v0.2` agar statistik prompt lama dan baru tidak tercampur.
- Alert "Bot nyaris selalu WAIT": saran diperbaiki (menurunkan MIN_CONFIDENCE tidak berguna bila sinyal bayangan = 0).
- Teks yang melebihi batas dipotong di batas kata dan diberi "…" (sebelumnya terpotong di tengah kata).

### Ditambahkan
- Field `condong` (LONG/SHORT/NETRAL) dan `kondisi_pemicu` (apa yang ditunggu saat WAIT), disimpan di koleksi `decisions`.
- Laporan: bagian "Diagnosis WAIT" (sebaran confidence, arah condong, model terpakai, 3 contoh analisa terbaru); batas panjang pesan 3900 karakter.
- Sinyal bayangan duplikat (arah sama, entry hampir sama, dalam 6 jam) tidak dicatat dua kali, supaya statistik tidak menggelembung.

## [0.1.1] - 2026-11-28

### Diubah
- Chart: label swing diganti `SwH`/`SwL` (sebelumnya `SH`/`SL`, mudah tertukar dengan stop loss); garis level berhenti di candle terakhir
  sehingga tidak menembus teks label; label diberi latar putih; level yang berdekatan digabung (prioritas: kemarin/sesi, swing HTF, swing panel, angka bulat);
  sumbu waktu memakai jam bulat WIB (M15 tiap 3 jam, H1 tiap 6 jam, H4 jam 07:00); legenda dipindah ke luar area plot; font harga swing diperbesar; label tanggal pindah ke bawah bila bertabrakan dengan harga swing high.
- Prompt AI: menjelaskan arti label `SwH/SwL`, `PDH/PDL`, `Asia/London H/L`.
- Workflow: `actions/checkout@v6` dan `actions/setup-python@v6` (Node 24; menghilangkan peringatan deprecation Node 20).
- Jadwal cron-job.org: tiap 5 menit, crontab UTC `1-59/5 12-20 * * 1-5`.
- Data sintetis (`demo.py`): candle H1/H4 disejajarkan dengan jam UTC seperti data asli, sehingga foto contoh Telegram menampilkan sumbu waktu yang sama dengan data nyata.

## [0.1.0] - 2026-11-27

Rilis pertama bot XAUUSD berbasis analisis gambar (menggantikan seluruh bot aturan `sinyalfx` lama).

### Ditambahkan
- Kolase 3 timeframe dalam satu gambar (matplotlib): M15 96 candle, H1 72 candle, H4 42 candle, lengkap dengan EMA,
  swing high/low (harga berlabel), level kunci (kemarin, sesi Asia/London, swing H1/H4, angka bulat), dan garis harga terakhir.
- Tabel angka pendukung yang dikirim bersama gambar (indikator, 6 candle M15 terakhir, jarak level dalam ATR, makro, berita).
- Analisis AI bergantian: Gemini 3.5 Flash-Lite, lalu Gemini 3.1 Flash-Lite, lalu Groq `qwen/qwen3.8-27b` (cadangan).
  Nama model dapat diganti lewat Variables GitHub tanpa mengubah kode.
- Prompt "70% trader profesional, 30% Expert Advisor" di `prompts/system_prompt.md` (opsional dirahasiakan lewat secret `PROMPT_TEXT`).
- Validator risiko berbasis kode, cooldown, batas sinyal harian, filter berita USD HIGH, dan jendela sesi New York (08:00-16:00 NY).
- Notifikasi Telegram `sendPhoto` hanya untuk sinyal LONG/SHORT (caption maks 1024 karakter).
- Pelacak hasil nyata (TP/SL, MFE/MAE) termasuk sinyal "bayangan" di bawah ambang confidence untuk kalibrasi.
- Semua keputusan dicatat di MongoDB Atlas (disimpan 180 hari) dan laporan kalibrasi (`mode report`).
- Alert sistem: data gagal, AI gagal, model cadangan terpakai, WAIT tinggi (>98% per hari atau nol sinyal beberapa hari), dan lainnya.
- Workflow `trade.yml` (dipicu cron-job.org), dengan mode uji: `check`, `ai_test`, `telegram_test`, `report`, `force`.

### Diubah
- Sumber harga: Twelve Data XAU/USD (spot). Yahoo Finance hanya untuk DXY dan ^TNX, maksimal sekali per jam, gagal-lunak.

### Dihapus
- Mesin aturan lama (`engine.py`), paper mode H4 `xau_*`, ringkasan harian/mingguan, dan perintah Telegram lama.
