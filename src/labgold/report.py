"""Laporan kalibrasi: keputusan terbaru dan hasil nyata (HTML Telegram). Dipecah otomatis bila lebih dari batas pesan Telegram."""
import datetime as dt
import math
import re
from collections import Counter

from .config import NY, VERSION_RULES, load_settings
from .notify import BULAN, esc, fmt_wib
from .tracker import filled_done, reach_rates, simulate_tp_pairs, stats_by_confidence

MSG_MAX = 3900          # batas pesan Telegram 4096; sisakan ruang aman
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23, 15: 2.13, 20: 2.09, 30: 2.04}


def decisions_by_day(store, now_ts, days=10):
    """{tanggal_NY: {'analyzed','wait','signal','final': Counter}} untuk hari-hari sebelum hari ini."""
    today = dt.datetime.fromtimestamp(now_ts, NY).date()
    out = {}
    for d in store.decisions_since(now_ts - days * 86400):
        day = dt.datetime.fromtimestamp(d["ts"], NY).date()
        if day >= today:
            continue
        o = out.setdefault(day, {"analyzed": 0, "wait": 0, "signal": 0, "final": Counter()})
        o["final"][d["final"]] += 1
        if d["final"] in ("WAIT", "DITOLAK", "BAWAH_AMBANG", "SIGNAL"):          # hanya yang benar-benar dianalisis AI
            o["analyzed"] += 1
            o["wait"] += 1 if d["final"] == "WAIT" else 0
            o["signal"] += 1 if d["final"] == "SIGNAL" else 0
    return dict(sorted(out.items()))


def _cut(x, n):
    x = " ".join(str(x or "").split())
    return x if len(x) <= n else x[:n - 1].rstrip() + "…"


def reason_key(r):
    """Samakan alasan penolakan yang hanya berbeda angkanya ('RR 1.34 di bawah minimum 1.5' dan 'RR 0.96 ...' jadi satu kelompok)."""
    r = re.sub(r"\([^)]*\)", "", str(r))
    r = re.sub(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)?", "#", r)          # angka diganti #, tetapi label seperti M15 / H1 dibiarkan
    return " ".join(r.split())


def _rr_low(r):
    return str(r).startswith("RR") and "di bawah" in str(r)


def proposals_section(docs):
    """Berapa usulan LONG/SHORT dari AI yang lolos validator, dan alasan penolakan (dikelompokkan)."""
    c = Counter(d["final"] for d in docs)
    n = c["SIGNAL"] + c["DITOLAK"] + c["BAWAH_AMBANG"]
    if not n:
        return []
    ok = c["SIGNAL"] + c["BAWAH_AMBANG"]
    L = ["", f"<b>Usulan arah dari AI</b>: {n} · lolos validator {ok} ({round(100 * ok / n)}%) · ditolak {c['DITOLAK']}"]
    rej = [d for d in docs if d["final"] == "DITOLAK"]
    if rej:
        only_rr = sum(1 for d in rej if d.get("validator") and all(_rr_low(r) for r in d["validator"]))
        L.append(f"• ditolak hanya karena RR di bawah minimum: {only_rr} dari {len(rej)}")
        keys = Counter(reason_key(r) for d in rej for r in set(d.get("validator", [])))
        L += [f"• {esc(k[:90])} — {v}x" for k, v in keys.most_common(5)]
    return L


def wait_section(docs, samples=2):
    """Diagnosis WAIT (hanya keputusan dengan versi aturan/prompt saat ini, karena arti confidence WAIT berubah antarversi)."""
    ws = [d for d in docs if d.get("final") == "WAIT" and d.get("rules") == VERSION_RULES]
    if not ws:
        return []
    L = ["", f"<b>Diagnosis WAIT</b> <i>(aturan {VERSION_RULES}, n={len(ws)})</i>"]
    conf = Counter(d.get("confidence") for d in ws)
    L.append("• confidence peluang terbaik: " + " · ".join(f"{k}: {v}x" for k, v in sorted(conf.items(), key=lambda kv: (kv[0] is None, kv[0]))))
    cond = Counter(d.get("condong") or "belum dicatat" for d in ws)
    L.append("• arah condong: " + " · ".join(f"{k} {v}" for k, v in cond.most_common()))
    mod = Counter(d.get("model") or "?" for d in ws)
    fb = sum(1 for d in ws if d.get("fallback"))
    L.append("• model: " + " · ".join(f"{esc(k)} {v}x" for k, v in mod.most_common()) + (f" (cadangan dipakai {fb}x)" if fb else ""))
    for d in sorted(ws, key=lambda x: x["ts"], reverse=True)[:samples]:
        line = f"• <i>{fmt_wib(d['ts'])}</i> [{d.get('condong') or '-'} · conf {d.get('confidence')}] {esc(_cut(d.get('analisa_gambar'), 150))}"
        if d.get("kondisi_pemicu"):
            line += f"\n   ↳ pemicu: {esc(_cut(d['kondisi_pemicu'], 100))}"
        L.append(line)
    return L


# ------------------------------------------------------------------ statistik hasil
def summarize(rs):
    """n, menang, total R, rata-rata R, dan interval keyakinan 95% kasar (None bila n < 3)."""
    n = len(rs)
    if not n:
        return None
    mean = sum(rs) / n
    ci = None
    if n >= 3:
        sd = math.sqrt(sum((x - mean) ** 2 for x in rs) / (n - 1))
        df = n - 1
        t = T95[max(k for k in T95 if k <= df)] if df < 30 else 1.96
        half = t * sd / math.sqrt(n)
        ci = (mean - half, mean + half)
    return {"n": n, "win": sum(1 for x in rs if x > 0), "sum": sum(rs), "mean": mean, "ci": ci}


def _sum_line(label, sm):
    ci = f" · CI95 kasar [{sm['ci'][0]:+.1f}, {sm['ci'][1]:+.1f}]" if sm["ci"] else ""
    return f"• {label}: n={sm['n']} · menang {sm['win']} · total {sm['sum']:+.2f}R · rata-rata <b>{sm['mean']:+.2f}R</b>{ci}"


def results_section(store, kind, title):
    sigs = [s for s in store.signals(kinds=(kind,)) if s.get("r") is not None]
    L = ["", f"<b>{title}</b> <i>(R bersih biaya)</i>"]
    if not sigs:
        return L + ["• belum ada hasil"]
    for v in sorted({s.get("rules_version", "?") for s in sigs}, reverse=True):
        L.append(_sum_line(f"aturan {v}" + (" (saat ini)" if v == VERSION_RULES else " (arsip)"), summarize([s["r"] for s in sigs if s.get("rules_version", "?") == v])))
    st = stats_by_confidence(store, kind, VERSION_RULES)
    if st:
        L.append(f"per confidence (aturan {VERSION_RULES}):")
        L += [f"   conf {k}: n={o['n']} · menang {o['win']} · {o['sum_r'] / o['n']:+.2f}R" for k, o in st.items()]
    return L


def weekly_r(store, kind="SIGNAL"):
    """[(senin, jumlah_sinyal, total_R)] per minggu New York (berdasarkan waktu sinyal ditutup), urut lama -> baru."""
    weeks = {}
    for s in store.signals(kinds=(kind,)):
        if s.get("r") is None or not s.get("closed_ts"):
            continue
        d = dt.datetime.fromtimestamp(s["closed_ts"], NY).date()
        mon = d - dt.timedelta(days=d.weekday())
        o = weeks.setdefault(mon, [0, 0.0])
        o[0] += 1
        o[1] += s["r"]
    return [(m, o[0], o[1]) for m, o in sorted(weeks.items())]


def weekly_section(store, now_ts, last=6):
    wk = weekly_r(store)
    if not wk:
        return []
    this_mon = dt.datetime.fromtimestamp(now_ts, NY).date()
    this_mon -= dt.timedelta(days=this_mon.weekday())
    done = [w for w in wk if w[0] < this_mon]
    L = ["", "<b>R per minggu (sinyal terkirim)</b>"]
    for mon, n, r in wk[-last:]:
        L.append(f"• minggu {mon.day} {BULAN[mon.month - 1]}: <b>{r:+.2f}R</b> ({n} sinyal){' · berjalan' if mon >= this_mon else ''}")
    if done:
        pos = sum(1 for w in done if w[2] >= 0)
        L.append(f"• minggu selesai yang tidak negatif: {pos} dari {len(done)} ({round(100 * pos / len(done))}%)")
    return L


def tp_section(store, cfg):
    """Seberapa jauh harga biasanya lanjut dan hasil simulasi bila TP dipasang di kR (semua sinyal terlacak: terkirim + bayangan)."""
    sigs = filled_done(store)
    if len(sigs) < 3:
        return []
    cost = cfg["spread"] + cfg["slip"]
    reach = reach_rates(sigs)
    L = ["", f"<b>Jarak TP</b> <i>(n={len(sigs)} sinyal terisi, terkirim + bayangan)</i>",
         "• pernah untung ≥: " + " · ".join(f"{k:g}R {round(100 * p)}%" for k, p in reach.items())]
    sims = []
    for k in (1.0, 1.5, 2.0, 3.0):
        pr = simulate_tp_pairs(sigs, k, cost)
        if pr:
            sims.append(f"TP {k:g}R: {sum(a for a, _ in pr) / len(pr):+.2f}R vs aktual {sum(b for _, b in pr) / len(pr):+.2f}R (n={len(pr)})")
    if sims:
        L.append("• simulasi rata-rata bila TP di (dibanding hasil aktual pada sinyal yang sama):")
        L += [f"   {x}" for x in sims]
    L.append("<i>Bandingkan simulasi hanya dengan 'aktual' di baris yang sama. Sinyal TP lama tanpa data pasca-TP dilewati untuk TP yang lebih jauh. Sampel kecil: baca sebagai arah, bukan bukti.</i>")
    return L


def build_report(store, now_ts, cfg=None):
    cfg = cfg or load_settings()
    L = ["<b>📈 LAPORAN LAB-GOLD</b>", f"<i>{fmt_wib(now_ts)}</i>", ""]
    docs = store.decisions_since(now_ts - 7 * 86400)
    c = Counter(d["final"] for d in docs)
    L.append("<b>Keputusan 7 hari</b>: " + (" · ".join(f"{k} {v}" for k, v in c.most_common()) or "belum ada"))
    L += proposals_section(docs)
    skip = Counter(d.get("reason", "")[:60] for d in docs if d["final"] == "SKIP")
    if skip:
        L += ["", "<b>Dilewati sebelum AI</b>"] + [f"• {esc(k)} — {v}x" for k, v in skip.most_common(3)]
    fk = Counter(f for d in docs if d["final"] == "SIGNAL" for f in d.get("faktor_kunci", []))
    if fk:
        L += ["", "<b>Faktor kunci pada sinyal</b>"] + [f"• {esc(k)} — {v}x" for k, v in fk.most_common(3)]
    L += wait_section(docs)
    L += results_section(store, "SIGNAL", "Hasil sinyal terkirim")
    L += weekly_section(store, now_ts)
    L += results_section(store, "SHADOW", "Hasil 'bayangan' (di bawah ambang, tidak dikirim)")
    L += tp_section(store, cfg)
    L += ["", "<i>Sampel kecil belum bermakna: tunggu puluhan hasil per kelompok sebelum mengubah ambang atau aturan. Bukan nasihat keuangan.</i>"]
    return "\n".join(L)


def split_message(text, limit=MSG_MAX):
    """Pecah teks panjang menjadi beberapa pesan, hanya di batas bagian (baris kosong) agar tag HTML tidak terpotong."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(block) > limit:                          # bagian tunggal terlalu panjang: pecah per baris
            lines, buf = block.split("\n"), ""
            for ln in lines:
                if buf and len(buf) + len(ln) + 1 > limit:
                    parts.append(buf)
                    buf = ln
                else:
                    buf = f"{buf}\n{ln}" if buf else ln
            block = buf
        if cur and len(cur) + len(block) + 2 > limit:
            parts.append(cur)
            cur = block
        else:
            cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        parts.append(cur)
    return parts
