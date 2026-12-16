"""Pelacak hasil nyata sinyal (dan sinyal 'bayangan' di bawah ambang confidence) dari candle M15 tertutup.
Konservatif: bila SL dan TP tersentuh di candle yang sama, SL dianggap lebih dulu. Hasil dalam R (kelipatan jarak SL), bersih biaya.
v0.1.3: setelah TP kena, harga tetap dipantau (maks cfg['post_tp_candles']) sampai menyentuh SL atau waktu habis. Datanya dipakai untuk mengukur
seberapa jauh harga biasanya lanjut dan 'bagaimana hasilnya andai TP lebih jauh' (lihat reach_rates dan simulate_tp)."""
import datetime as dt

from .config import VERSION_RULES

OPEN = ("PENDING", "ACTIVE")
KINDS = ("SIGNAL", "SHADOW")
FILLED_DONE = ("HIT_TP", "HIT_SL", "CLOSED_TIME")


def create_signal(store, res, ctx, candle_ts, now_ts, kind="SIGNAL", meta=None):
    sid = f"{'S-' if kind == 'SHADOW' else ''}XAUUSD-{candle_ts}"
    if any(s["id"] == sid for s in store.signals()):
        return None
    dist = abs(res["entry"] - res["stop_loss"])
    sig = {"id": sid, "kind": kind, "rules_version": VERSION_RULES, "symbol": "XAUUSD", "direction": res["status"],
           "entry": res["entry"], "sl": res["stop_loss"], "tp": res["take_profit"], "entry_type": res["tipe_entry"],
           "confidence": res["confidence"], "pola": res["pola_visual"], "analisa": res["analisa_gambar"],
           "faktor_kunci": res["faktor_kunci"], "jebakan": res["jebakan_terdeteksi"],
           "sl_dist": dist, "rr": round(abs(res["take_profit"] - res["entry"]) / dist, 2),
           "atr_m15": ctx["atr_m15"], "price_at_signal": ctx["price"], "created_ts": now_ts, "candle_ts": candle_ts,
           "status": "PENDING", "last_ts": candle_ts, "last_close": None, "filled_ts": None, "mfe": 0.0, "mae": 0.0,
           "r": None, "closed_ts": None, "note": "", "bars": 0}
    sig.update(meta or {})
    store.add_signal(sig)
    return sig


def is_dup_shadow(store, res, ctx, now_ts, cfg):
    """True bila sinyal bayangan searah dengan entry hampir sama sudah ada dalam jendela waktu (kebersihan data statistik)."""
    for s in store.signals(kinds=("SHADOW",)):
        if s["direction"] == res["status"] and now_ts - s["created_ts"] <= cfg["dup_window_h"] * 3600 \
                and abs(s["entry"] - res["entry"]) <= cfg["dup_entry_atr"] * ctx["atr_m15"]:
            return True
    return False


def _close(s, status, ts, note, r):
    s.update(status=status, closed_ts=int(ts), note=note, r=None if r is None else round(r, 3))


def _r(s, px, cost):
    d = 1 if s["direction"] == "LONG" else -1
    return d * (px - s["entry"]) / s["sl_dist"] - cost / s["sl_dist"]


def process(s, rows, now_ts, cfg):
    """Putar ulang candle M15 tertutup sejak pengecekan terakhir. Mengembalikan True bila sinyal selesai."""
    buy = s["direction"] == "LONG"
    cost = cfg["spread"] + cfg["slip"]
    entry, sl, tp, dist = s["entry"], s["sl"], s["tp"], s["sl_dist"]
    for c in rows:
        if s["status"] not in OPEN:
            break
        ts, o, h, l, cl = c
        if ts <= s["last_ts"]:
            continue
        just_filled = False
        if s["status"] == "PENDING":
            if s["entry_type"] == "MARKET":
                beyond = o <= sl if buy else o >= sl
                far = abs(o - entry) > cfg["fill_max_atr"] * s["atr_m15"]
                if beyond or far:
                    _close(s, "EXPIRED", ts + 900, "harga sudah jauh dari entry / melewati SL, tidak terisi", None)
                    s["last_ts"], s["last_close"] = ts, cl
                    break
                s["status"], s["filled_ts"] = "ACTIVE", ts
            else:
                if ts - s["candle_ts"] > cfg["limit_valid_candles"] * 900:
                    _close(s, "EXPIRED", ts, "order limit kedaluwarsa", None)
                    break
                touched = (l <= entry) if buy else (h >= entry)
                if not touched:
                    if (cl <= sl) if buy else (cl >= sl):
                        _close(s, "EXPIRED", ts + 900, "harga menembus SL sebelum entry terisi", None)
                        s["last_ts"], s["last_close"] = ts, cl
                        break
                    s["last_ts"], s["last_close"] = ts, cl
                    continue
                s["status"], s["filled_ts"], just_filled = "ACTIVE", ts, True
        if just_filled:      # urutan di dalam candle tidak diketahui: untung hanya dihitung sampai close candle isi
            fav = max(0.0, (cl - entry) if buy else (entry - cl)) / dist
        else:
            fav = ((h - entry) if buy else (entry - l)) / dist
        adv = ((entry - l) if buy else (h - entry)) / dist
        hit_sl = (l <= sl) if buy else (h >= sl)
        hit_tp = (h >= tp) if buy else (l <= tp)
        s["mae"] = max(s["mae"], adv)
        if not hit_sl:       # candle yang menyentuh SL: SL dianggap lebih dulu, jadi untung di candle itu tidak dihitung
            s["mfe"] = max(s["mfe"], fav)
        s["bars"] += 1
        if hit_sl:
            gap = (o < sl) if buy else (o > sl)
            _close(s, "HIT_SL", ts + 900, "SL tersentuh", _r(s, o if gap else sl, cost))
        elif hit_tp and not just_filled:
            _close(s, "HIT_TP", ts + 900, "TP tersentuh", _r(s, tp, cost))
            _start_post(s, ts)
        else:
            d = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
            if d.weekday() == 4 and d.hour * 60 + d.minute >= 20 * 60 + 45:
                _close(s, "CLOSED_TIME", ts + 900, "ditutup sebelum akhir pekan", _r(s, cl, cost))
            elif s["bars"] >= cfg["max_hold_candles"]:
                _close(s, "CLOSED_TIME", ts + 900, "batas waktu tahan terlampaui", _r(s, cl, cost))
        s["last_ts"], s["last_close"] = ts, cl
    return s["status"] not in OPEN


def _start_post(s, ts):
    """TP kena: mulai pantau kelanjutan harga (tidak mengubah hasil sinyal, hanya data untuk analisis jarak TP)."""
    s["post"] = {"open": True, "last_ts": int(ts), "mfe": round(max(s["mfe"], s.get("rr") or 0.0), 3),
                 "bars": 0, "end": None, "end_r": None}


def track_post(s, rows, cfg):
    """Lanjutkan pantauan pasca-TP. Berhenti saat harga menyentuh SL (TP yang lebih jauh akan gagal), saat batas candle, atau akhir pekan.
    Mengembalikan True bila pantauan selesai."""
    p = s.get("post")
    if not p or not p.get("open"):
        return False
    buy = s["direction"] == "LONG"
    entry, sl, dist = s["entry"], s["sl"], s["sl_dist"]
    cost_r = (cfg["spread"] + cfg["slip"]) / dist
    for c in rows:
        ts, o, h, l, cl = c
        if ts <= p["last_ts"]:
            continue
        p["last_ts"] = int(ts)
        if (l <= sl) if buy else (h >= sl):          # SL tersentuh: untung di candle ini tidak dihitung (konservatif)
            p.update(open=False, end="sl", end_r=round(-1 - cost_r, 3))
            return True
        fav = ((h - entry) if buy else (entry - l)) / dist
        p["mfe"] = round(max(p["mfe"], fav), 3)
        p["bars"] += 1
        d = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        if (d.weekday() == 4 and d.hour * 60 + d.minute >= 20 * 60 + 45) or p["bars"] >= cfg["post_tp_candles"]:
            sign = 1 if buy else -1
            p.update(open=False, end="time", end_r=round(sign * (cl - entry) / dist - cost_r, 3))
            return True
    return False


def update_signals(store, m15_rows, now_ts, cfg):
    """Perbarui semua sinyal terbuka (SIGNAL dan SHADOW). Mengembalikan daftar sinyal yang baru selesai."""
    done = []
    for s in store.signals(OPEN):
        before = (s["status"], s["last_ts"])
        finished = process(s, m15_rows, now_ts, cfg)
        if (s["status"], s["last_ts"]) != before:
            store.update_signal(s)
        if finished:
            done.append(s)
    for s in store.signals(("HIT_TP",)):              # pasca-TP: tidak memengaruhi hasil, hanya data analisis
        p = s.get("post")
        if p and p.get("open"):
            before = (p["last_ts"], p["open"])
            track_post(s, m15_rows, cfg)
            if (p["last_ts"], p["open"]) != before:
                store.update_signal(s)
    return done


def stats_by_confidence(store, kind="SIGNAL", rules=None):
    """{confidence: {'n','win','sum_r'}} dari sinyal yang punya hasil (bukan EXPIRED). rules=None: semua versi aturan."""
    out = {}
    for s in store.signals(kinds=(kind,)):
        if s.get("r") is None or (rules is not None and s.get("rules_version") != rules):
            continue
        o = out.setdefault(int(s["confidence"]), {"n": 0, "win": 0, "sum_r": 0.0})
        o["n"] += 1
        o["win"] += 1 if s["r"] > 0 else 0
        o["sum_r"] += s["r"]
    return dict(sorted(out.items()))


# ------------------------------------------------------------------ analisis jarak TP (data pasca-TP)
def eff_mfe(s):
    """Untung terjauh (dalam R) yang tercapai sebelum SL. Untuk sinyal TP: memakai data pasca-TP bila ada (bila tidak, batas bawah)."""
    p = s.get("post")
    if s.get("status") == "HIT_TP" and p:
        return max(s.get("mfe", 0.0), p.get("mfe", 0.0))
    return s.get("mfe", 0.0)


def filled_done(store, kinds=("SIGNAL", "SHADOW"), rules=None):
    """Sinyal yang sempat terisi dan sudah selesai (punya hasil R)."""
    out = []
    for s in store.signals(FILLED_DONE, kinds):
        if s.get("filled_ts") and s.get("r") is not None and (rules is None or s.get("rules_version") == rules):
            out.append(s)
    return out


def reach_rates(sigs, ks=(1.0, 1.5, 2.0, 3.0)):
    """{k: persentase sinyal yang pernah untung >= kR sebelum SL}."""
    if not sigs:
        return {}
    return {k: sum(1 for s in sigs if eff_mfe(s) >= k - 1e-6 or (s["status"] == "HIT_TP" and k <= (s.get("rr") or 0) + 0.005)) / len(sigs)
            for k in ks}


def simulate_tp_pairs(sigs, k, cost):
    """[(hasil_simulasi, hasil_aktual)] andai TP semua sinyal ada di kR (entry dan SL tetap).
    Sinyal yang tidak bisa dinilai dilewati (mis. sinyal TP lama tanpa data pasca-TP untuk k yang lebih jauh dari TP aslinya).
    Pasangan ini dibandingkan pada sinyal yang SAMA, supaya sinyal yang dilewati tidak membuat simulasi tampak lebih buruk atau lebih baik."""
    out = []
    for s in sigs:
        cost_r = cost / s["sl_dist"]
        if eff_mfe(s) >= k - 1e-6 or (s["status"] == "HIT_TP" and k <= (s.get("rr") or 0) + 0.005):
            sim = k - cost_r
        elif s["status"] in ("HIT_SL", "CLOSED_TIME"):
            sim = s["r"]
        else:                                          # TP asli kena, tetapi harga tidak sampai kR
            p = s.get("post")
            if not (p and p.get("end") and p.get("end_r") is not None):
                continue
            sim = p["end_r"]
        out.append((sim, s["r"]))
    return out


def simulate_tp(sigs, k, cost):
    """Daftar hasil R andai TP semua sinyal ada di kR (hanya sinyal yang bisa dinilai)."""
    return [sim for sim, _ in simulate_tp_pairs(sigs, k, cost)]
