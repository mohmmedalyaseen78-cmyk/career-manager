import json, os, sys, tempfile, threading, unittest, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.server import serve
from engine.worldgen import build_world
from engine import devplan as D, attrs as A, play as P, db, negotiation as N

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestDev(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        w = os.path.join(cls.tmp, "w.db"); build_world(w, seed=5)
        cls.srv, cls.game = serve(os.path.join(cls.tmp, "s"), w, os.path.join(ROOT, "ui"))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.call("career/new", dict(club_id=3, name="t"))
        cls.con = cls.game.con
        D.process(cls.con)

    @classmethod
    def call(cls, ep, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}/api/{ep}", data=json.dumps(body or {}).encode(), method="POST")
        return json.loads(urllib.request.urlopen(req).read())

    def advance(self, days):
        from datetime import date, timedelta
        d = date.fromisoformat(self.con.execute("SELECT cur_date FROM career_info").fetchone()[0]) + timedelta(days=days)
        with self.con:
            self.con.execute("UPDATE career_info SET cur_date=?", (d.isoformat(),))

    def pl(self, pos=None):
        sq = db.squad(self.con, self.con.execute("SELECT club_id FROM career_info").fetchone()[0])
        return [p for p in sq if pos is None or p["pos"] == pos][0]

    def test_cost_and_age_tables(self):
        self.assertEqual([D.cost(v) for v in (40, 50, 60, 70, 80, 90)], [13, 18, 23, 28, 33, 38])
        self.assertAlmostEqual(D.cost(98), 42)
        self.assertEqual(D.cost(10), 10)
        self.assertEqual(D.age_factor(17), 1.25); self.assertEqual(D.age_factor(25), 1.0); self.assertEqual(D.age_factor(36), 0.22)

    def test_plan_weights_sum_and_use_real_attrs(self):
        for k, v in D.PLANS.items():
            if v["w"]:
                self.assertTrue(all(a in A.IDX for a in v["w"]), k)
        p = self.pl("ST")
        for plan in ("st_poacher", "balanced", "weakness"):
            w = D.weights(plan, "ST", list(A.unpack(p["attrs"])))
            self.assertAlmostEqual(sum(w.values()), 100, delta=0.5)
        self.assertGreater(len(D.PLANS), 24)

    def test_tick_once_and_idempotent(self):
        p = self.pl()
        D.info_for(self.con, p["id"])
        before = self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0]
        D.process(self.con); D.process(self.con)          # same date: nothing happens
        self.assertEqual(before, self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0])
        self.advance(7); self.assertEqual(D.process(self.con), 1)
        x1 = self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0]
        self.assertEqual(D.process(self.con), 0)          # reload / reopen: not counted twice
        self.assertEqual(x1, self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0])
        self.advance(28); self.assertEqual(D.process(self.con), 4)
        self.advance(84); self.assertEqual(D.process(self.con), 12)

    def test_fractions_kept_and_multiplier_clamped(self):
        p = self.pl()
        i = D.info_for(self.con, p["id"])
        self.assertTrue(0.45 <= i["factors"]["total"] <= 1.65)
        self.assertTrue(any(0 < a["xp"] or a["rate"] > 0 for a in i["attrs"]))

    def test_age_and_potential_ordering(self):
        def fac(age, ovr, pot, pos="ST", style="normal", share=.6, inj=0):
            p = dict(pos=pos, birth_date=f"{2026 - age}-06-01", ovr=ovr, potential=pot, injury_days=inj)
            return D.factors(p, dict(style=style, intensity="standard"), 2026, share, 6.8, 5)["total"]
        self.assertGreater(fac(17, 62, 88), fac(20, 62, 70))          # young high potential develops fastest
        self.assertGreater(fac(20, 62, 70), fac(25, 80, 81))          # near ceiling is slow
        self.assertGreater(fac(24, 70, 80), fac(34, 70, 80))
        self.assertGreater(fac(22, 70, 80, share=.9), fac(22, 70, 80, share=.05))   # bench still progresses (>0.45 floor)
        self.assertGreaterEqual(fac(22, 70, 80, share=.05), 0.45)

    def test_group_curves_and_gk(self):
        self.assertGreater(D._tab(D._TILT["pace"], 20), D._tab(D._TILT["pace"], 34))
        self.assertGreater(D._tab(D._TILT["technical"], 29), D._tab(D._TILT["pace"], 29))   # technical lasts longer than pace
        self.assertGreater(D.age_factor(31, gk=True), D.age_factor(31))
        # a 34-year-old declines in pace but slowly (not a sudden drop)
        r = D._decline_rate("sprint_speed", 34, "normal")
        self.assertTrue(0 < r < 3); self.assertEqual(D._decline_rate("vision", 29, "normal"), 0)

    def test_switch_plan_keeps_progress_and_cooldown(self):
        p = self.pl("ST") if any(x["pos"] == "ST" for x in db.squad(self.con, self.con.execute("SELECT club_id FROM career_info").fetchone()[0])) else self.pl()
        self.advance(14); D.process(self.con)
        a = D.set_plan(self.con, p["id"], "balanced")
        xp0 = self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0]
        with self.assertRaises(ValueError):
            D.set_plan(self.con, p["id"], "weakness")                 # too soon
        self.assertEqual(xp0, self.con.execute("SELECT xp FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()[0])   # no free points, nothing lost
        self.advance(14); D.process(self.con)
        D.set_plan(self.con, p["id"], D.DEFAULT_FOR[p["pos"]])

    def test_attr_cap_99_and_progression(self):
        p = self.pl(); D.info_for(self.con, p["id"])
        row = dict(self.con.execute("SELECT * FROM dev_state WHERE player_id=?", (p["id"],)).fetchone())
        pp = dict(p); at = [97] * 35; pp["attrs"] = bytes(at)
        row["plan"] = "balanced"; row["xp"] = "{}"
        tmp, _ = D.tick_player(self.con, pp, row, 2026, "2026-09-01", 400, dict(age=22, total=1.65), 1)
        self.assertTrue(max(tmp) <= 99)

    def test_http_and_persistence(self):
        p = self.pl()
        r = self.call("dev/player", dict(id=p["id"]))
        self.assertIn("attrs", r); self.assertTrue(r["options"])
        o = self.call("dev/overview")
        self.assertEqual(len(o["players"]), len(db.squad(self.con, self.con.execute("SELECT club_id FROM career_info").fetchone()[0])) + len(db.squad(self.con, -2)))
        self.assertEqual(self.call("dev/period", dict(weeks=8))["period"], 8)
        self.assertIn("error", self.call("dev/period", dict(weeks=5)))



class TestPresets(unittest.TestCase):
    def test_presets_flow(self):
        T = TestDev
        T.setUpClass() if not hasattr(T, "port") else None
        c = T.call
        r = c("presets", dict(act="list"))
        self.assertEqual(len(r["presets"]), 3)
        c("prefs", dict(formation="5-3-2", mentality="defensive", line="low", roles={"LB:0": "attacking", "RB:0": "defensive"}))
        r = c("presets", dict(act="save", name="خطتي"))
        pid = [x for x in r["presets"] if x["name"] == "خطتي"][0]["id"]
        c("prefs", dict(formation="4-3-3", mentality="attacking"))
        r = c("presets", dict(act="apply", id=pid))
        self.assertEqual(r["prefs"]["formation"], "5-3-2"); self.assertEqual(r["prefs"]["roles"]["LB:0"], "attacking")
        self.assertEqual(r["prefs"]["line"], "low")
        r = c("presets", dict(act="default", id=pid)); self.assertTrue([x for x in r["presets"] if x["id"] == pid][0]["default"])
        r = c("presets", dict(act="delete", id=pid)); self.assertEqual(len(r["presets"]), 3)

    def test_formations_valid(self):
        from engine.match import FORMATIONS
        self.assertGreaterEqual(len(FORMATIONS), 30)
        for k, v in FORMATIONS.items():
            self.assertEqual(len(v), 11, k); self.assertEqual(v[0], "GK")
        self.assertGreaterEqual(sum(1 for k in FORMATIONS if k.startswith("4-3-3")), 4)

    def test_position_penalty(self):
        self.assertEqual(A.position_penalty("CB", "CB"), 0)
        self.assertLess(A.position_penalty("CB", "RB"), A.position_penalty("CB", "ST"))
        self.assertLess(A.position_penalty("CM", "CDM"), A.position_penalty("CM", "ST"))
        self.assertGreater(A.position_penalty("GK", "ST"), 0.5)


class TestSetPieces(unittest.TestCase):
    def test_captain_and_takers(self):
        T = TestDev
        T.setUpClass() if not hasattr(T, "port") else None
        sq = T.call("squad")
        top = max(sq["players"], key=lambda p: p["ovr"])
        self.assertEqual(sq["captain"], top["id"])                       # automatic captain = best player
        self.assertTrue([p for p in sq["players"] if p["cap"]])
        other = [p for p in sq["players"] if p["pos"] != "GK" and p["id"] != top["id"]][0]
        T.call("prefs", dict(captain=other["id"], pk=other["id"], ck_r=other["id"]))
        sq = T.call("squad")
        self.assertEqual(sq["captain"], other["id"]); self.assertEqual(sq["prefs"]["pk"], other["id"])

    def test_match_with_set_pieces_runs(self):
        T = TestDev
        T.setUpClass() if not hasattr(T, "port") else None
        ms, meta = P.start_live(T.game.con)
        self.assertTrue(ms.S[0].captain and ms.S[1].captain)
        ms.advance()                       # play to the end (set pieces, free kicks, corners and penalties all run)
        self.assertTrue(ms.finished)
        for e in ms.events:
            self.assertIn(e.get("how"), (None, "fk", "corner"))


class TestListing(unittest.TestCase):
    def test_sale_and_loan_listing_flow(self):
        from engine import listing as LS
        from datetime import date, timedelta
        T = TestDev
        T.setUpClass() if not hasattr(T, "port") else None
        con = T.game.con
        P.put_setting(con, "listings", {})
        info = con.execute("SELECT club_id,cur_date FROM career_info").fetchone()
        sq = sorted(db.squad(con, info["club_id"]), key=lambda p: p["ovr"])
        young = [p for p in sq if p["injury_days"] == 0 and p["pos"] != "GK"][0]
        r = T.call("list/set", dict(pid=young["id"], kind="loan"))
        self.assertNotIn("error", r, r)
        self.assertEqual([x for x in r["players"] if x["id"] == young["id"]][0]["kind"], "loan")
        cur = date.fromisoformat(info["cur_date"]); got = None
        for d in range(60):
            with con:
                con.execute("UPDATE career_info SET cur_date=?", ((cur + timedelta(days=d)).isoformat(),))
            if not P.window((cur + timedelta(days=d)).isoformat())[0]:
                break
            LS.generate_loans(con)
            if LS.loan_offers(con):
                got = LS.loan_offers(con)[0]; break
        if got is None:
            self.skipTest("no club in range for this player in the test world"); return
        self.assertTrue(got["fee"] > 0)
        tb = N.get_finance(con, info["club_id"])["transfer_budget"]
        r = T.call("loanoffer", dict(id=got["id"], act="accept"))
        self.assertNotIn(young["id"], [p["id"] for p in db.squad(con, info["club_id"])])
        self.assertEqual(N.get_finance(con, info["club_id"])["transfer_budget"], tb + got["fee"])
        self.assertEqual(len(r["loaned"]), 1)
        P.return_loans(con)
        self.assertIn(young["id"], [p["id"] for p in db.squad(con, info["club_id"])])

    def test_listing_limit(self):
        T = TestDev
        T.setUpClass() if not hasattr(T, "port") else None
        con = T.game.con
        sq = db.squad(con, con.execute("SELECT club_id FROM career_info").fetchone()[0])
        errs = [T.call("list/set", dict(pid=p["id"], kind="sale")) for p in sq[:11]]
        self.assertTrue(any("error" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
