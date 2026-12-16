"""Putar ulang usulan AI yang ditolak validator: bagaimana hasilnya andai tetap diambil?
Memakai data keputusan di MongoDB dan candle M15 dari Twelve Data (1 permintaan). TIDAK menulis apa pun ke database.
Hasil dikirim ke bot alert (bukan ke log publik GitHub)."""
import re

from .data import DataError, clean_candles
from .notify import fmt_wib
from .report import _rr_low, _sum_line, summarize
from .store import MemoryStore
from .tracker import OPEN, create_signal, process

ATR_RE = re.compile(r"\[M15\] close[^\n]*?\| ATR ([0-9]+(?:\.[0-9]+)?)")
GROUPS = ("hanya RR rendah", "alasan lain")


def parse_atr(doc):
    if doc.get("atr_m15"):
        return float(doc["atr_m15"])
    m = ATR_RE.search(doc.get("table") or "")
    return float(m.group(1)) if m else None


def valid_geometry(d):
    e, sl, tp = d.get("entry"), d.get("stop_loss"), d.get("take_profit")
    if d.get("status") not in ("LONG", "SHORT") or None in (e, sl, tp):
        return False
    return (sl < e < tp) if d["status"] == "LONG" else (tp < e < sl)


def group_of(d):
    v = d.get("validator") or []
    return GROUPS[0] if v and all(_rr_low(r) for r in v) else GROUPS[1]


def replay_decisions(docs, rows, cfg):
    """docs: keputusan DITOLAK. rows: candle M15 tertutup. Usulan yang mirip (arah sama, entry dekat, dalam jendela duplikat) dihitung sekali."""
    seen, out = [], []
    for d in sorted(docs, key=lambda x: x["ts"]):
        if d.get("final") != "DITOLAK" or not valid_geometry(d):
            continue
        atr = parse_atr(d)
        if not atr or not rows or rows[0][0] > d["candle_ts"]:      # tanpa ATR atau data harga belum mencakup waktu itu: lewati
            continue
        if any(x["status"] == d["status"] and d["ts"] - x["ts"] <= cfg["dup_window_h"] * 3600
               and abs(x["entry"] - d["entry"]) <= cfg["dup_entry_atr"] * atr for x in seen):
            continue
        seen.append(d)
        res = {"status": d["status"], "confidence": d.get("confidence", 1), "pola_visual": "", "tipe_entry": d.get("tipe_entry") or "MARKET",
               "entry": d["entry"], "stop_loss": d["stop_loss"], "take_profit": d["take_profit"],
               "analisa_gambar": "", "faktor_kunci": [], "jebakan_terdeteksi": []}
        sig = create_signal(MemoryStore(), res, {"price": d.get("price") or d["entry"], "atr_m15": atr}, d["candle_ts"], d["ts"], "SHADOW")
        process(sig, rows, d["ts"], cfg)
        out.append({"group": group_of(d), "status": sig["status"], "r": sig["r"], "rr": sig["rr"], "dir": d["status"]})
    return out


def format_replay(results, total_rej, days, now_ts):
    L = ["<b>🔁 PUTAR ULANG USULAN DITOLAK</b>", f"<i>{fmt_wib(now_ts)} · {days} hari terakhir · simulasi, bukan sinyal nyata</i>", "",
         f"Ditolak validator: {total_rej} · diputar ulang (unik): {len(results)}"]
    if not results:
        return "\n".join(L + ["", "Tidak ada usulan yang bisa diputar ulang."])
    for g in GROUPS:
        rs = [r for r in results if r["group"] == g]
        if not rs:
            continue
        L += ["", f"<b>{g}</b> · {len(rs)} usulan · RR rata-rata {sum(r['rr'] for r in rs) / len(rs):.2f}"]
        sm = summarize([r["r"] for r in rs if r["r"] is not None])
        L.append(_sum_line("selesai (terisi)", sm) if sm else "• belum ada yang selesai")
        cnt = {k: sum(1 for r in rs if r["status"] == k) for k in ("HIT_TP", "HIT_SL", "CLOSED_TIME", "EXPIRED")}
        op = sum(1 for r in rs if r["status"] in OPEN)
        L.append(f"• TP {cnt['HIT_TP']} · SL {cnt['HIT_SL']} · tutup waktu {cnt['CLOSED_TIME']} · tidak terisi {cnt['EXPIRED']} · masih terbuka {op}")
    L += ["", "<i>Sampel kecil: ini petunjuk arah untuk memutuskan apakah layak melonggarkan RR minimum, bukan bukti. Tunggu sampel bertambah. Bukan nasihat keuangan.</i>"]
    return "\n".join(L)


def run_replay(store, td, atg, now_ts, cfg, days=14):
    docs = [d for d in store.decisions_since(now_ts - days * 86400) if d.get("final") == "DITOLAK"]
    if not docs:
        atg.send(format_replay([], 0, days, now_ts), html=True)
        print("Replay: tidak ada keputusan DITOLAK.")
        return 0
    earliest = min(d["ts"] for d in docs)
    n = min(5000, int((now_ts - earliest) / 900 * 0.8) + 300)        # perkiraan jumlah candle M15 (akhir pekan tidak ada candle)
    try:
        rows = clean_candles(td.fetch("M15", n), "M15", now_ts)
    except DataError as e:
        print(f"Replay gagal: {e}")
        return 1
    results = replay_decisions(docs, rows, cfg)
    ok = atg.send(format_replay(results, len(docs), days, now_ts), html=True)
    print(f"Replay: {len(docs)} ditolak, {len(results)} diputar, candle {len(rows)}, kredit Twelve Data {td.calls}, kirim {'OK' if ok else 'GAGAL'}")
    return 0 if ok else 1
