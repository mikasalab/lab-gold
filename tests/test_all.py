import json
import unittest

from helpers import CFG, NOW, FakeTG, OfflineSession, Resp

from labgold import ai, main as lg_main, replay
from labgold.chart import render
from labgold.data import DataError, clean_candles, get_candles
from labgold.demo import FakeTD, make_rows
from labgold.indicators import adx, atr, rsi, swings, to_df
from labgold.notify import fmt_caption
from labgold.session import session_state
from labgold.snapshot import build_table, compute_levels, frames_from_rows
from labgold.store import MemoryStore
from labgold.config import VERSION_RULES
from labgold.report import build_report, reason_key, split_message, summarize, wait_section
from labgold.tracker import create_signal, eff_mfe, is_dup_shadow, process, reach_rates, simulate_tp, simulate_tp_pairs, track_post, update_signals
from labgold.validator import precheck, validate

CTX = {"price": 4030.0, "atr_m15": 3.0, "atr_h1": 8.0}


def res(status="LONG", entry=4030.0, sl=4024.0, tp=4042.0, conf=7, tipe="MARKET"):
    return {"status": status, "pola_visual": "uji", "confidence": conf, "tipe_entry": tipe, "entry": entry, "stop_loss": sl,
            "take_profit": tp, "analisa_gambar": "uji analisa", "faktor_kunci": ["a", "b"], "jebakan_terdeteksi": []}


class TestData(unittest.TestCase):
    def test_clean_drops_forming_and_dups(self):
        rows = [[0, 1, 2, 0.5, 1.5], [900, 1, 2, 0.5, 1.5], [900, 1, 2, 0.5, 1.6], [1800, 1, 2, 0.5, 1.5]]
        out = clean_candles(rows, "M15", 2700)
        self.assertEqual([r[0] for r in out], [0, 900, 1800])           # 1800 + 900 <= 2700 -> tertutup
        out = clean_candles(rows, "M15", 2000)
        self.assertEqual([r[0] for r in out], [0, 900])
        self.assertEqual(out[1][4], 1.6)                                # duplikat: versi terakhir dipakai

    def test_invalid_ohlc(self):
        with self.assertRaises(DataError):
            clean_candles([[0, 1, 0.5, 2, 1]], "M15", 10_000)

    def test_cache_saves_credits(self):
        store, td = MemoryStore(), FakeTD(NOW)
        get_candles(store, td, "M15", NOW)
        get_candles(store, td, "M15", NOW + 60)
        self.assertEqual(td.calls, 1)
        get_candles(store, td, "M15", NOW + 1000)                       # candle baru seharusnya sudah ada
        self.assertEqual(td.calls, 2)


class TestIndicators(unittest.TestCase):
    def test_basic(self):
        df = to_df(make_rows(NOW)["H1"])
        self.assertTrue(0 <= rsi(df.close).iloc[-1] <= 100)
        self.assertGreater(atr(df).iloc[-1], 0)
        self.assertTrue(0 <= adx(df).iloc[-1] <= 100)
        sw = swings(df.tail(100).reset_index(drop=True), 3)
        self.assertTrue(any(s["kind"] == "H" for s in sw) and any(s["kind"] == "L" for s in sw))


def pipeline():
    rows = make_rows(NOW)
    rows = {tf: [r for r in rows[tf] if r[0] + {"M15": 900, "H1": 3600, "H4": 14400}[tf] <= NOW] for tf in rows}
    frames = frames_from_rows(rows)
    levels = compute_levels(frames, NOW)
    return frames, levels


class TestChart(unittest.TestCase):
    def test_render_and_table(self):
        frames, levels = pipeline()
        png = render(frames, levels)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertLess(len(png), 3_000_000)
        from PIL import Image
        import io
        self.assertEqual(Image.open(io.BytesIO(png)).size, (1600, 2100))
        table, ctx = build_table(frames, levels, {}, ["Berita USD HIGH: tidak ada"], NOW, CFG)
        for k in ("[H4]", "[H1]", "[M15]", "Level di atas harga", "Makro:", "WIB"):
            self.assertIn(k, table)
        self.assertLess(len(table), 4000)


class TestValidator(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(validate(res(), CTX, CFG, (), NOW), [])

    def test_geometry(self):
        self.assertTrue(validate(res(sl=4035), CTX, CFG))                          # SL di atas entry untuk LONG
        self.assertTrue(validate(res("SHORT", sl=4024, tp=4042), CTX, CFG))

    def test_rr_and_sl_bounds(self):
        self.assertTrue(any("RR" in r for r in validate(res(tp=4033), CTX, CFG)))
        self.assertTrue(any("terlalu dekat" in r for r in validate(res(sl=4029, tp=4034), CTX, CFG)))
        self.assertTrue(any("terlalu lebar" in r for r in validate(res(sl=4000, tp=4100), CTX, CFG)))

    def test_entry_location(self):
        self.assertTrue(any("MARKET" in r for r in validate(res(entry=4040, sl=4034, tp=4052), CTX, CFG)))
        self.assertTrue(any("sisi yang salah" in r for r in validate(res(tipe="LIMIT", entry=4033, sl=4027, tp=4045), CTX, CFG)))
        self.assertEqual(validate(res(tipe="LIMIT", entry=4027, sl=4021, tp=4039), CTX, CFG), [])

    def test_duplicate(self):
        prev = [{"kind": "SIGNAL", "direction": "LONG", "entry": 4029.5, "created_ts": NOW - 1800}]
        self.assertTrue(any("duplikat" in r for r in validate(res(), CTX, CFG, prev, NOW)))

    def test_precheck(self):
        st = MemoryStore()
        self.assertIsNone(precheck(st, NOW, CFG, True, None, NOW - 36000))
        self.assertIn("sesi", precheck(st, NOW, CFG, False, None, NOW - 36000))
        self.assertIn("berita", precheck(st, NOW, CFG, True, {"title": "CPI"}, NOW - 36000))
        create_signal(st, res(), CTX, NOW - 600, NOW - 600)
        self.assertIn("terbuka", precheck(st, NOW, CFG, True, None, NOW - 36000))


class TestTracker(unittest.TestCase):
    def sig(self, **kw):
        st = MemoryStore()
        return create_signal(st, res(**kw), CTX, 1000, 1000)

    def test_tp(self):
        s = self.sig()
        process(s, [[1000, 4030, 4031, 4029, 4030.5], [1900, 4030.5, 4043, 4030, 4042]], 5000, CFG)
        self.assertEqual(s["status"], "HIT_TP")
        self.assertAlmostEqual(s["r"], 2 - 0.30 / 6, places=2)

    def test_sl_first_when_both(self):
        s = self.sig()
        process(s, [[1900, 4030, 4045, 4020, 4030]], 5000, CFG)
        self.assertEqual(s["status"], "HIT_SL")
        self.assertLess(s["r"], -1)

    def test_market_expired_far(self):
        s = self.sig()
        process(s, [[1900, 4040, 4041, 4039, 4040]], 5000, CFG)
        self.assertEqual(s["status"], "EXPIRED")

    def test_limit_fill_then_tp(self):
        s = self.sig(tipe="LIMIT", entry=4027, sl=4021, tp=4039)
        process(s, [[1900, 4030, 4031, 4029, 4030]], 5000, CFG)
        self.assertEqual(s["status"], "PENDING")
        process(s, [[2800, 4030, 4030.5, 4026.5, 4029], [3700, 4029, 4040, 4028, 4039]], 5000, CFG)
        self.assertEqual(s["status"], "HIT_TP")

    def test_update_signals_persists(self):
        st = MemoryStore()
        create_signal(st, res(), CTX, 1000, 1000)
        done = update_signals(st, [[1900, 4030, 4043, 4030, 4042]], 5000, CFG)
        self.assertEqual(len(done), 1)
        self.assertEqual(st.signals()[0]["status"], "HIT_TP")


class TestNotify(unittest.TestCase):
    def test_caption_limit(self):
        st = MemoryStore()
        s = create_signal(st, res(), CTX, 1000, 1000)
        s["analisa"] = "x" * 300
        s["faktor_kunci"] = ["faktor panjang " * 5] * 4
        cap = fmt_caption(s, NOW)
        import re
        plain = re.sub(r"</?[a-z]+>", "", cap)
        self.assertLessEqual(len(plain), 1000)
        for k in ("LONG", "Pola", "Confidence", "Entry", "SL", "TP", "Analisa", "WIB"):
            self.assertIn(k, cap)


class TestSession(unittest.TestCase):
    def test_states(self):
        import datetime as dt
        u = lambda y, m, d, h, mi=0: int(dt.datetime(y, m, d, h, mi, tzinfo=dt.timezone.utc).timestamp())
        self.assertEqual(session_state(NOW, CFG)[:2], (True, True))
        self.assertEqual(session_state(u(2026, 12, 2, 12), CFG)[:2], (False, False))             # 07:00 NY
        self.assertEqual(session_state(u(2026, 12, 2, 20, 30), CFG)[:2], (True, False))          # 15:30 NY: akhir sesi
        self.assertEqual(session_state(u(2026, 12, 5, 15), CFG)[:2], (False, False))             # Sabtu
        self.assertEqual(session_state(u(2026, 11, 26, 15), CFG)[2], "libur pasar AS")           # Thanksgiving
        self.assertEqual(session_state(u(2026, 7, 1, 13), CFG)[:2], (True, True))                # musim panas 09:00 NY
        self.assertFalse(session_state(u(2026, 12, 4, 19, 30), CFG)[1])                          # Jumat 14:30 NY: tutup lebih awal


class FakeSession:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def post(self, url, **kw):
        self.calls.append(url)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


GOOD = {"status": "LONG", "pola_visual": "pin bar", "confidence": 7, "tipe_entry": "LIMIT", "entry": 1, "stop_loss": 0.5, "take_profit": 2.5,
        "analisa_gambar": "ok", "faktor_kunci": ["EMA"], "jebakan_terdeteksi": []}


def gem(payload):
    return Resp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})


class TestAI(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ai.parse_result('<think>x</think>```json\n{"status":"buy","confidence":15,"entry":"1.5"}\n```')["status"], "LONG")
        r = ai.parse_result('{"status":"WAIT","entry":5,"confidence":0}')
        self.assertEqual((r["entry"], r["confidence"]), (None, 1))
        with self.assertRaises(ai.AIError):
            ai.parse_result("tidak ada json")
        with self.assertRaises(ai.AIError):
            ai.parse_result('{"status":"MAYBE"}')

    def test_chain_fallback(self):
        s = FakeSession([Resp(429, {}), Resp(500, {}), Resp(500, {}), Resp(500, {}), Resp(200, {"choices": [{"message": {"content": json.dumps(GOOD)}}]})])
        import labgold.ai as m
        m.time.sleep = lambda *_: None
        import os
        os.environ.update(GEMINI_API_KEY="k", GROQ_API_KEY="k")
        out, meta = ai.analyze(b"png", "tabel", s)
        self.assertEqual(meta["provider"], "groq")
        self.assertTrue(meta["fallback"])
        self.assertEqual(len(meta["attempts"]), 2)
        self.assertEqual(out["status"], "LONG")

    def test_all_fail(self):
        import os
        os.environ.update(GEMINI_API_KEY="k", GROQ_API_KEY="k")
        s = FakeSession([Resp(429, {})] * 3)
        with self.assertRaises(ai.AIError):
            ai.analyze(b"png", "t", s)


class TestRun(unittest.TestCase):
    def setUp(self):
        self.store, self.td, self.tg, self.atg = MemoryStore(), FakeTD(NOW), FakeTG(), FakeTG()
        frames, levels = pipeline()
        _, self.ctx = build_table(frames, levels, {}, [], NOW, CFG)

    def ai_long(self, conf=7):
        c = self.ctx
        d = 1.5 * c["atr_m15"]

        def fn(png, table, session=None):
            self.assertEqual(png[:4], b"\x89PNG")
            self.assertIn("[H4]", table)
            r = res("LONG", c["price"], c["price"] - d, c["price"] + 2 * d, conf)
            return r, {"provider": "gemini", "model": "m", "latency_ms": 5, "attempts": [], "fallback": False}
        return fn

    def go(self, now=NOW, fn=None, **kw):
        return lg_main.run(self.store, self.td, self.tg, self.atg, now, CFG, session=OfflineSession(), ai_fn=fn or self.ai_long(), **kw)

    def test_signal_flow(self):
        out = self.go()
        self.assertEqual(out["result"], "SIGNAL")
        self.assertEqual(len(self.tg.photos), 1)
        self.assertLessEqual(len(self.tg.photos[0][1]), 1024)
        self.assertEqual(len(self.store.signals(kinds=("SIGNAL",))), 1)
        d = self.store.decisions_since(0)
        self.assertEqual((len(d), d[0]["final"]), (1, "SIGNAL"))
        self.assertIn("[H4]", d[0]["table"])
        self.assertEqual(self.go().get("skipped"), "sudah dianalisis")
        self.assertEqual(len(self.tg.photos), 1)

    def test_decision_stores_atr(self):
        self.go()
        d = self.store.decisions_since(0)[0]
        self.assertAlmostEqual(d["atr_m15"], self.ctx["atr_m15"], places=2)
        self.assertEqual(d["rules"], VERSION_RULES)

    def test_next_candle_blocked_by_open_signal(self):
        self.go()
        out = self.go(NOW + 900)
        self.assertEqual(out["result"], "SKIP")
        self.assertEqual(len(self.tg.photos), 1)

    def test_below_threshold_is_shadow(self):
        out = self.go(fn=self.ai_long(conf=4))
        self.assertEqual(out["result"], "BAWAH_AMBANG")
        self.assertEqual(self.tg.photos, [])
        self.assertEqual(len(self.store.signals(kinds=("SHADOW",))), 1)

    def test_rejected_and_wait(self):
        def bad(png, table, session=None):
            r = res("LONG", self.ctx["price"], self.ctx["price"] + 1, self.ctx["price"] + 2)
            return r, {"provider": "g", "model": "m", "latency_ms": 1, "attempts": [], "fallback": False}
        self.assertEqual(self.go(fn=bad)["result"], "DITOLAK")
        w = lambda png, table, session=None: ({**res("WAIT"), "entry": None, "stop_loss": None, "take_profit": None},
                                               {"provider": "g", "model": "m", "latency_ms": 1, "attempts": [], "fallback": False})
        self.assertEqual(self.go(NOW + 900, fn=w)["result"], "WAIT")

    def test_ai_failure_retries_then_gives_up(self):
        def boom(png, table, session=None):
            raise ai.AIError("semua gagal")
        for k in range(3):
            self.assertEqual(self.go(NOW + 60 * k, fn=boom)["result"], "ERROR")
        self.assertEqual(self.store.decisions_since(0)[-1]["final"], "ERROR")
        self.assertTrue(any("Semua model AI gagal" in t for t in self.atg.texts))

    def test_outside_session_does_nothing(self):
        out = self.go(NOW - 4 * 3600)                                  # 06:01 NY
        self.assertIn("skipped", out)
        self.assertEqual(self.td.calls, 0)

    def test_daily_wait_alert(self):
        import datetime as dt
        for day in (29, 30, 1):                                        # hari-hari sebelumnya, semua WAIT
            ts = int(dt.datetime(2026, 11 if day > 20 else 12, day, 15, tzinfo=dt.timezone.utc).timestamp())
            for k in range(12):
                self.store.add_decision({"ts": ts + k * 900, "final": "WAIT", "candle_ts": ts})
        self.go()
        self.assertTrue(any("nyaris selalu WAIT" in t for t in self.atg.texts))


class TestV02(unittest.TestCase):
    def test_parse_new_fields(self):
        r = ai.parse_result('{"status":"WAIT","confidence":5,"condong":"short","kondisi_pemicu":"tunggu close di bawah 3650"}')
        self.assertEqual((r["condong"], r["kondisi_pemicu"], r["confidence"]), ("SHORT", "tunggu close di bawah 3650", 5))
        self.assertEqual(ai.parse_result('{"status":"WAIT"}')["condong"], "")                  # tidak diisi model
        self.assertEqual(ai.parse_result('{"status":"buy","condong":"SHORT"}')["condong"], "LONG")   # status menang

    def test_txt_cuts_at_word(self):
        out = ai._txt("kata " * 100, 50)
        self.assertLessEqual(len(out), 50)
        self.assertTrue(out.endswith("…") and not out.endswith("ka…") or out.endswith("kata…"))

    def test_shadow_dedup(self):
        st = MemoryStore()
        create_signal(st, res(conf=4), CTX, NOW - 900, NOW - 900, "SHADOW")
        self.assertTrue(is_dup_shadow(st, res(entry=4030.5), CTX, NOW, CFG))
        self.assertFalse(is_dup_shadow(st, res(entry=4040, sl=4034, tp=4052), CTX, NOW, CFG))
        self.assertFalse(is_dup_shadow(st, res("SHORT", sl=4036, tp=4018), CTX, NOW, CFG))

    def test_report_wait_section(self):
        st = MemoryStore()
        for k in range(5):
            st.add_decision({"ts": NOW - 900 * k, "candle_ts": NOW, "final": "WAIT", "rules": VERSION_RULES, "confidence": 3 + k % 3,
                             "condong": "SHORT", "kondisi_pemicu": "tunggu pullback ke 3650", "analisa_gambar": "uji " * 80,
                             "model": "gemini-3.5-flash-lite", "fallback": False})
        st.add_decision({"ts": NOW - 5000, "candle_ts": NOW, "final": "WAIT", "rules": "v0.1", "confidence": 7})   # versi lama: diabaikan
        txt = build_report(st, NOW)
        self.assertIn("Diagnosis WAIT", txt)
        self.assertIn("n=5", txt)
        self.assertIn("pemicu", txt)
        self.assertLess(len(txt), 4096)
        self.assertEqual(wait_section([]), [])


SIG = dict(status="HIT_TP", rr=1.5, mfe=1.6, sl_dist=6.0, r=1.45, filled_ts=1, post=None)


class TestV03(unittest.TestCase):
    def sig(self, **kw):
        return create_signal(MemoryStore(), res(**kw), CTX, 1000, 1000)

    # ---- pelacak: MFE konservatif dan pemantauan pasca-TP
    def test_mfe_ignores_sl_candle(self):
        s = self.sig()
        process(s, [[1900, 4030, 4045, 4020, 4030]], 5000, CFG)          # SL dan TP di candle sama: SL dulu
        self.assertEqual(s["status"], "HIT_SL")
        self.assertEqual(s["mfe"], 0)
        self.assertGreater(s["mae"], 1)

    def test_limit_fill_candle_counts_favorable_only_to_close(self):
        s = self.sig(tipe="LIMIT", entry=4027, sl=4021, tp=4039)
        process(s, [[2800, 4030, 4034, 4026.5, 4029]], 5000, CFG)
        self.assertEqual(s["status"], "ACTIVE")
        self.assertAlmostEqual(s["mfe"], (4029 - 4027) / 6, places=3)    # bukan (4034-4027)/6

    def test_post_tp_tracking(self):
        s = self.sig()                                                    # LONG 4030, SL 4024, TP 4042 (RR 2)
        process(s, [[1900, 4030, 4043, 4030, 4042]], 5000, CFG)
        self.assertEqual(s["status"], "HIT_TP")
        self.assertTrue(s["post"]["open"])
        self.assertGreaterEqual(s["post"]["mfe"], 2.0)
        self.assertFalse(track_post(s, [[2800, 4042, 4048, 4040, 4047]], CFG))      # harga lanjut naik: masih dipantau
        self.assertAlmostEqual(s["post"]["mfe"], 3.0, places=2)
        self.assertTrue(track_post(s, [[3700, 4047, 4049, 4023, 4025]], CFG))       # lalu menyentuh SL: selesai, untung candle itu tidak dihitung
        self.assertEqual(s["post"]["end"], "sl")
        self.assertAlmostEqual(s["post"]["mfe"], 3.0, places=2)
        self.assertEqual(s["status"], "HIT_TP")                                    # hasil sinyal asli tidak berubah
        self.assertAlmostEqual(eff_mfe(s), 3.0, places=2)

    def test_post_tp_time_limit(self):
        s = self.sig()
        process(s, [[1900, 4030, 4043, 4030, 4042]], 5000, CFG)
        cfg = {**CFG, "post_tp_candles": 2}
        track_post(s, [[2800, 4042, 4044, 4040, 4043], [3700, 4043, 4045, 4041, 4044]], cfg)
        self.assertFalse(s["post"]["open"])
        self.assertEqual(s["post"]["end"], "time")

    def test_update_signals_tracks_post_tp(self):
        st = MemoryStore()
        create_signal(st, res(), CTX, 1000, 1000)
        update_signals(st, [[1900, 4030, 4043, 4030, 4042]], 5000, CFG)
        update_signals(st, [[1900, 4030, 4043, 4030, 4042], [2800, 4042, 4050, 4041, 4049]], 6000, CFG)
        s = st.signals()[0]
        self.assertEqual(s["status"], "HIT_TP")
        self.assertAlmostEqual(s["post"]["mfe"], (4050 - 4030) / 6, places=2)

    # ---- jarak TP: tingkat tercapai dan simulasi
    def test_reach_and_simulate(self):
        a = {**SIG, "post": {"mfe": 3.2, "end": "sl", "end_r": -1.05, "open": False}, "mfe": 1.6}      # TP 1.5R kena, lanjut sampai 3.2R
        b = {**SIG, "status": "HIT_SL", "mfe": 0.4, "r": -1.05}
        rr = reach_rates([a, b], (1.0, 1.5, 3.0, 3.5))
        self.assertEqual((rr[1.0], rr[1.5], rr[3.0], rr[3.5]), (0.5, 0.5, 0.5, 0.0))
        self.assertAlmostEqual(sum(simulate_tp([a, b], 1.5, 0.3)) / 2, (1.45 - 1.05) / 2, places=3)
        self.assertAlmostEqual(sum(simulate_tp([a, b], 3.0, 0.3)) / 2, (2.95 - 1.05) / 2, places=3)
        self.assertEqual(simulate_tp([a, b], 3.5, 0.3), [-1.05, -1.05])                          # TP terlalu jauh: sinyal A akan berakhir di SL
        old = {**SIG}                                                                             # sinyal lama tanpa data pasca-TP
        self.assertEqual(simulate_tp([old], 3.0, 0.3), [])                                       # tidak bisa dinilai: dilewati
        pr = simulate_tp_pairs([a, b, old], 3.5, 0.3)                                            # pasangan (simulasi, aktual) pada sinyal yang sama
        self.assertEqual(pr, [(-1.05, 1.45), (-1.05, -1.05)])
        self.assertEqual(len(simulate_tp_pairs([a, b, old], 1.5, 0.3)), 3)                       # k <= TP asli: sinyal lama tetap bisa dinilai

    # ---- laporan
    def test_reason_key_groups_numbers(self):
        self.assertEqual(reason_key("RR 1.34 di bawah minimum 1.5"), reason_key("RR 0.96 di bawah minimum 1.5"))
        self.assertEqual(reason_key("entry MARKET 1.20 dari harga (2.0 ATR) melebihi 0.6 ATR M15"), "entry MARKET # dari harga melebihi # ATR M15")
        self.assertNotEqual(reason_key("RR 1.3 di bawah minimum 1.5"), reason_key("SL terlalu dekat (1.0 < 0.8 ATR M15)"))

    def test_summarize(self):
        sm = summarize([1.5, -1.0, 2.0])
        self.assertEqual((sm["n"], sm["win"]), (3, 2))
        self.assertAlmostEqual(sm["mean"], 2.5 / 3, places=4)
        self.assertLess(sm["ci"][0], sm["mean"] < sm["ci"][1] and sm["ci"][0] + 1e-9 or 0)
        self.assertIsNone(summarize([1.0])["ci"])
        self.assertIsNone(summarize([]))

    def test_report_sections(self):
        st = MemoryStore()
        for k, why in enumerate(["RR 1.34 di bawah minimum 1.5", "RR 0.96 di bawah minimum 1.5", "SL terlalu dekat (1.0 < 0.8 ATR M15)"]):
            st.add_decision({"ts": NOW - 900 * k, "candle_ts": NOW, "final": "DITOLAK", "validator": [why], "rules": VERSION_RULES})
        st.add_decision({"ts": NOW - 5000, "candle_ts": NOW, "final": "SIGNAL", "validator": [], "rules": VERSION_RULES, "faktor_kunci": ["EMA"]})
        for k in (1000, 2000, 3000):
            create_signal(st, res(), CTX, k, k)
        update_signals(st, [[3900, 4030, 4043, 4030, 4042]], 9000, CFG)
        update_signals(st, [[3900, 4030, 4043, 4030, 4042], [4800, 4042, 4050, 4041, 4049]], 9500, CFG)
        txt = build_report(st, NOW)
        for k in ("Usulan arah dari AI", "ditolak hanya karena RR", "RR # di bawah minimum # — 2x", "Hasil sinyal terkirim", "CI95",
                  "R per minggu", "Jarak TP", "pernah untung", "simulasi rata-rata", "vs aktual", VERSION_RULES):
            self.assertIn(k, txt)
        self.assertNotIn("1.34", txt)                                                              # angka tidak lagi memecah kelompok alasan

    def test_split_message(self):
        text = "\n\n".join(f"<b>Bagian {i}</b>\n" + "isi " * 150 for i in range(12))
        parts = split_message(text, 3900)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 3900 for p in parts))
        self.assertEqual("\n\n".join(parts), text)
        self.assertEqual(split_message("pendek"), ["pendek"])

    # ---- replay usulan yang ditolak
    def _docs(self):
        rows = [r for r in make_rows(NOW)["M15"] if r[0] + 900 <= NOW]
        out = []
        for idx, d, why in ((-40, "LONG", "RR 1.17 di bawah minimum 1.5"), (-39, "LONG", "RR 1.17 di bawah minimum 1.5"), (-25, "SHORT", "SL terlalu dekat (1.0 < 0.8 ATR M15)")):
            c = rows[idx]
            e = round(c[4], 2)
            sl, tp = (e - 6, e + 7) if d == "LONG" else (e + 3, e - 8)
            out.append({"ts": c[0] + 930, "candle_ts": c[0], "final": "DITOLAK", "status": d, "tipe_entry": "MARKET", "entry": e, "stop_loss": sl,
                        "take_profit": tp, "confidence": 6, "price": e, "validator": [why], "table": "[M15] close 4000.00 | EMA20 1 | EMA50 1 | RSI 50 | ATR 3.00 | ADX 10"})
        c = rows[-10]
        out.append({"ts": c[0] + 930, "candle_ts": c[0], "final": "DITOLAK", "status": "LONG", "tipe_entry": "MARKET", "entry": 4000.0, "stop_loss": 4010.0,
                    "take_profit": 4020.0, "confidence": 6, "price": 4000.0, "validator": ["urutan harga salah"], "table": ""})     # geometri salah: dilewati
        out.append({"ts": c[0] + 930, "candle_ts": c[0], "final": "WAIT", "status": "WAIT"})                                          # bukan DITOLAK: dilewati
        return rows, out

    def test_replay_decisions(self):
        rows, docs = self._docs()
        out = replay.replay_decisions(docs, rows, CFG)
        self.assertEqual(len(out), 2)                                                                # duplikat digabung, yang tidak valid dilewati
        self.assertEqual([o["group"] for o in out], ["hanya RR rendah", "alasan lain"])
        d = docs[0]
        exp = create_signal(MemoryStore(), {"status": "LONG", "confidence": 6, "pola_visual": "", "tipe_entry": "MARKET", "entry": d["entry"], "stop_loss": d["stop_loss"],
                                            "take_profit": d["take_profit"], "analisa_gambar": "", "faktor_kunci": [], "jebakan_terdeteksi": []},
                            {"price": d["entry"], "atr_m15": 3.0}, d["candle_ts"], d["ts"], "SHADOW")
        process(exp, rows, d["ts"], CFG)
        self.assertEqual(out[0]["status"], exp["status"])
        self.assertEqual(out[0]["r"], exp["r"])
        self.assertEqual(replay.parse_atr({"table": docs[0]["table"]}), 3.0)
        self.assertIsNone(replay.parse_atr({"table": ""}))

    def test_replay_skips_when_price_history_too_short(self):
        rows, docs = self._docs()
        self.assertEqual(replay.replay_decisions(docs, rows[-5:], CFG), [])

    def test_run_replay_sends_to_alert_bot(self):
        _, docs = self._docs()
        st, td, atg = MemoryStore(), FakeTD(NOW), FakeTG()
        for d in docs:
            st.add_decision(d)
        self.assertEqual(replay.run_replay(st, td, atg, NOW, CFG), 0)
        self.assertEqual(td.calls, 1)
        self.assertIn("PUTAR ULANG", atg.texts[0])
        self.assertIn("hanya RR rendah", atg.texts[0])
        empty = FakeTG()
        self.assertEqual(replay.run_replay(MemoryStore(), td, empty, NOW, CFG), 0)
        self.assertIn("Tidak ada", empty.texts[0])

    # ---- tabel, prompt, rantai model
    def test_table_has_new_blocks(self):
        frames, levels = pipeline()
        table, _ = build_table(frames, levels, {}, [], NOW, CFG)
        for k in ("Range hari ini", "ADR", "sinyal baru masih boleh", "[utama:", "[minor:", "ATR H1", "Level di atas harga", "Level di bawah harga"):
            self.assertIn(k, table)
        self.assertLess(len(table), 4000)

    def test_prompt_v03(self):
        text = ai.PROMPT_FILE.read_text(encoding="utf-8")
        seg = text[text.index("KELUARAN"):]
        self.assertLess(seg.index('"analisa_gambar"'), seg.index('"entry"'))                         # penalaran sebelum angka
        self.assertLess(seg.index('"faktor_kunci"'), seg.index('"stop_loss"'))
        for k in ("tipe_entry LIMIT", "ADR", "kolam likuiditas"):
            self.assertIn(k, text)
        for k in ("analisa_gambar", "faktor_kunci", "jebakan_terdeteksi", "status", "condong", "pola_visual", "tipe_entry", "entry", "stop_loss", "take_profit", "confidence", "kondisi_pemicu"):
            self.assertIn(f'"{k}"', seg)

    def test_model_chain_has_no_duplicates(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"GEMINI_MODEL": "gemini-4-hydrogen", "GEMINI_FALLBACK_MODEL": "gemini-4-hydrogen", "GROQ_MODEL": "qwen/qwen3.8-27b"}):
            chain = ai.model_chain()
        self.assertEqual(chain, [("gemini", "gemini-4-hydrogen"), ("groq", "qwen/qwen3.8-27b")])

    def test_fakeTD_outputsize(self):
        td = FakeTD(NOW)
        self.assertEqual(len(td.fetch("M15", 50)), 50)
        self.assertEqual(len(td.fetch("M15")), len(td.rows["M15"]))


if __name__ == "__main__":
    unittest.main()
