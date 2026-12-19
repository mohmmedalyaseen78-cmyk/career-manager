"""Local game server: serves the UI and a small JSON API over the engine. Binds 127.0.0.1 only; no network access."""
import json
import mimetypes
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if getattr(sys, "frozen", False):
    ROOT = getattr(sys, "_MEIPASS", ROOT)
sys.path.insert(0, ROOT)
from engine.stadiums_ar import stadium_of
from engine.derbies import derby_name
from engine import devplan as DV, listing as LS, news as NW
from engine import attrs as A, comps, db, jobs as J, manager as M, negotiation as N, play as P, season as S  # noqa: E402
from engine.career import CareerManager  # noqa: E402

POS_GROUP = {"GK": "GK", "CB": "DF", "LB": "DF", "RB": "DF", "CDM": "MF", "CM": "MF", "CAM": "MF", "LM": "MF", "RM": "MF",
             "LW": "FW", "RW": "FW", "ST": "FW"}
GRP_POS = {"GK": ["GK"], "DF": ["CB", "LB", "RB"], "MF": ["CDM", "CM", "CAM", "LM", "RM"], "FW": ["LW", "RW", "ST"]}


def _positions(at, pos, ovr, own):
    """Natural positions plus at most a few adjacent ones he can really cover (max 4)."""
    from engine import talents as T
    out = [(q, A.ovr_at(at, q)) for q in [pos] + [x for x in own if x != pos]]
    extra = sorted(((q, A.ovr_at(at, q)) for q in T.ADJ.get(pos, []) if q not in own), key=lambda t: -t[1])
    out += [t for t in extra if t[1] >= ovr - 4]
    return [dict(pos=q, ovr=v, natural=q in own) for q, v in out[:4]]


class Game:
    def __init__(self, saves_dir, world_path, ui_dir):
        self.saves, self.world, self.ui = saves_dir, world_path, ui_dir
        self.cm = CareerManager(saves_dir, world_path)
        self.con = None
        self.cid = None
        self.live = None  # (MatchSession, meta)
        self.lock = threading.RLock()
        self.shutdown_timer = None
        self.world_info = db.open_world(world_path).execute("SELECT key,value FROM meta").fetchall()

    # ---------- helpers
    def meta(self):
        return {r[0]: r[1] for r in self.world_info}

    def info(self):
        return self.con.execute("SELECT * FROM career_info").fetchone()

    def cname(self, cid):
        r = self.con.execute("SELECT name_ar,name FROM world.clubs WHERE id=?", (cid,)).fetchone()
        return (r[0] or r[1]) if r else "—"

    def venue(self, cid):
        r = self.con.execute("SELECT stadium,name,COALESCE(name_ar,name) FROM world.clubs WHERE id=?", (cid,)).fetchone()
        return (r[0] or stadium_of(r[1], r[2])) if r else None

    def pjson(self, p, detail=False, own=True):
        season = self.info()["season"]
        at = list(A.unpack(p["attrs"])) if isinstance(p["attrs"], (bytes, bytearray)) else list(p["attrs"])
        d = dict(id=p["id"], name=p.get("name_ar") or p.get("name"), pos=p["pos"], pos2=[x for x in (p["pos2"] or "").split(",") if x],
                 age=season - int(p["birth_date"][:4]), ovr=p["ovr"], form=p["form"], fitness=p["fitness"], morale=p["morale"],
                 injury=p["injury_days"], status=p["status"], wage=p["wage"], value=p["value"],
                 left=max(0, (p["contract_end"] or season) - season), grp=POS_GROUP[p["pos"]],
                 face=A.gk_stats(at) if p["pos"] == "GK" else A.main_stats(at))
        if own:
            d["pot"] = p["potential"]
        if detail:
            d["attrs"] = dict(zip(A.ATTRS, at))
            own_pos = {p["pos"], *d["pos2"]}
            d["positions"] = _positions(at, p["pos"], p["ovr"], own_pos)
        return d

    def get_player(self, pid):
        r = self.con.execute("SELECT * FROM v_player WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None

    # ---------- boot / careers
    def boot(self):
        lg = [dict(r) for r in db.open_world(self.world).execute("SELECT id,code,name_ar,name,country,tier FROM leagues ORDER BY id")]
        w = db.open_world(self.world)
        clubs = [dict(r) for r in w.execute("SELECT id,league_id,name_ar,name,reputation FROM clubs ORDER BY reputation DESC")]
        return dict(world=self.meta(), careers=self.cm.list_careers(), leagues=lg, clubs=clubs, open=self.cid)

    def open_career(self, cid):
        self.close()
        self.con = self.cm.open(cid)
        self.cid = cid
        J.ensure_schema(self.con)
        M.ensure_profile(self.con)
        comps.ensure_season(self.con)
        from engine import academy as AC
        AC.ensure(self.con)
        if not self.con.execute("SELECT 1 FROM academy").fetchone():
            AC.refill(self.con)
        return self.home()

    def new_career(self, club_id, name):
        name = M.validate_name(name)
        cid = self.cm.create(int(club_id), name)
        return self.open_career(cid)

    def close(self):
        if self.con:
            try:
                self.cm.autosave(self.con)
                self.con.close()
            except Exception:
                pass
        self.con, self.cid, self.live = None, None, None

    def save(self):
        self.cm.autosave(self.con, backup=True)
        return dict(ok=True)

    # ---------- home
    def tasks(self):
        info, t = self.info(), []
        season, user = info["season"], info["club_id"]
        if S.next_date(self.con) is None:
            t.append(dict(prio=0, kind="season", text="انتهى الموسم — راجع الإنجازات وابدأ الموسم الجديد", go="office"))
        for p in db.squad(self.con, user):
            if p["injury_days"] > 0:
                t.append(dict(prio=1, kind="injury", text=f"{p['name_ar']} مصاب ({p['injury_days']} يوماً)", go="squad", pid=p["id"]))
            elif p["status"] == 1:
                t.append(dict(prio=2, kind="susp", text=f"{p['name_ar']} موقوف هذه المباراة", go="squad", pid=p["id"]))
            elif (p["contract_end"] or season) <= season and p["ovr"] >= 60 and not self._on_loan(p["id"]):
                t.append(dict(prio=2, kind="contract", text=f"عقد {p['name_ar']} ينتهي هذا الموسم", go="squad", pid=p["id"]))
        for r in self.con.execute("SELECT id,state FROM negotiation WHERE status IN ('active','agreed') ORDER BY id DESC LIMIT 5"):
            st = N.from_json(r[1])
            pn = self.get_player(st["ctx"]["player"]["id"])
            t.append(dict(prio=1, kind="offer", text=f"مفاوضة مفتوحة: {pn['name_ar']}", go="transfers", nid=r[0]))
        for o in J.pending_offers(self.con):
            t.append(dict(prio=3, kind="job", text=f"عرض تدريب من {o['payload']['club']['name']}", go="office"))
        t.sort(key=lambda x: x["prio"])
        return t[:8]

    def news(self):
        info = self.info()
        season, user = info["season"], info["club_id"]
        lid = J.league_of(self.con, user)
        n = []
        bc = J.board_confidence(self.con)
        if bc["played"] >= 5 and bc["value"] < 35:
            n.insert(0, dict(kind="الإدارة", title="الإدارة قلقة من النتائج", line="إن استمر الوضع ستُخفَّض ميزانية الانتقالات نهاية الموسم"))
        elif bc["played"] >= 5 and bc["value"] >= 80:
            n.insert(0, dict(kind="الإدارة", title="الإدارة راضية جداً عن عملك", line="مكافأة مالية تنتظرك نهاية الموسم"))
        unhappy = [p for p in db.squad(self.con, user) if p["morale"] < 42][:2]
        for p in unhappy:
            n.insert(0, dict(kind="غرفة الملابس", title=f"{p['name_ar'] if p.get('name_ar') else p['name']} غير سعيد", line="معنوياته منخفضة؛ أشركه أو حدّثه عن خططك — الروح تؤثر على أدائه"))
        for o in J.pending_offers(self.con):
            n.append(dict(kind="مدربون", title=f"{o['payload']['club']['name']} يرغب بالتعاقد معك", line="راجع العروض في مكتب النادي"))
        return n

    def feed(self, b):
        items, more = NW.page(self.con, b.get("before"), 20, b.get("kind") or None)
        if not b.get("before") and not b.get("kind"):
            items = [dict(x, id=0, date=None, pri=2) for x in self.news()] + items
        return dict(items=items, more=more, kinds=list(NW.KINDS) + ["صفقات", "ناديك"])

    def home(self):
        c = self.con
        info = self.info()
        season, user = info["season"], info["club_id"]
        lid = J.league_of(c, user)
        lg = c.execute("SELECT name_ar,name,tier,country FROM world.leagues WHERE id=?", (lid,)).fetchone()
        tbl = S.table(c, season, lid)
        pos = next((i + 1 for i, r in enumerate(tbl) if r["club_id"] == user), None)
        fin = N.get_finance(c, user)
        prof = M.get_profile(c)
        fx = P.next_user_fixture(c)
        nxt = None
        if fx:
            opp = fx["away_id"] if fx["home_id"] == user else fx["home_id"]
            nxt = dict(venue=self.venue(fx["home_id"]), comp=self.comp_name(fx["league_id"]), id=fx["id"], date=fx["date"], round=fx["round"], home=fx["home_id"] == user, opp=opp, opp_name=self.cname(opp), derby=derby_name(c, user, opp),
                       opp_pos=next((i + 1 for i, r in enumerate(tbl) if r["club_id"] == opp), None))
        last = c.execute("SELECT f.*,r.hg,r.ag FROM fixtures f JOIN results r ON r.fixture_id=f.id WHERE (f.home_id=? OR f.away_id=?) "
                         "ORDER BY f.date DESC LIMIT 1", (user, user)).fetchone()
        lm = last and dict(comp=self.comp_name(last["league_id"]), date=last["date"], round=last["round"], home=self.cname(last["home_id"]), away=self.cname(last["away_id"]),
                           hg=last["hg"], ag=last["ag"], fid=last["id"])
        rows = [dict(pos=i + 1, club=self.cname(r["club_id"]), id=r["club_id"], p=r["p"], w=r["w"], d=r["d"], l=r["l"], gf=r["gf"], ga=r["ga"],
                     gd=r["gf"] - r["ga"], pts=r["pts"], me=r["club_id"] == user) for i, r in enumerate(tbl)]
        conf = J.board_confidence(c)
        ph = M.photo_paths(c, self.saves)
        return dict(photo=ph["version"] if ph["has_photo"] else 0, season=f"{season}/{(season + 1) % 100:02d}", season_year=season, date=info["cur_date"], finished=S.next_date(c) is None,
                    club=dict(id=user, name=info["club_name"], league=lg["name_ar"] or lg["name"], tier=lg["tier"], position=pos,
                              league_size=len(tbl), transfer_budget=fin["transfer_budget"], wage_budget=fin["wage_budget"]),
                    manager=dict(name=info["manager_name"], reputation=prof["reputation"]),
                    board=dict(level=conf["level"], value=conf["value"], objective=conf["objective"]),
                    next=nxt, last=lm, tasks=self.tasks(), news=self.news()[:4], table=rows, prefs=P.get_prefs(c),
                    world=self.meta().get("kind", ""), settings=dict(difficulty=P.get_setting(c, "difficulty", "realistic")))

    # ---------- squad
    def squad(self):
        info = self.info()
        sq = sorted(db.squad(self.con, info["club_id"]), key=lambda p: -p["ovr"])
        stats = {r["player_id"]: r for r in self.con.execute("SELECT * FROM player_season_stats WHERE season=?", (info["season"],))}
        out = []
        for p in sq:
            j = self.pjson(p, detail=True)
            s = stats.get(p["id"])
            j["stats"] = dict(apps=s["apps"], goals=s["goals"], assists=s["assists"], rating=round(s["rating_sum"] / s["rated"], 1) if s and s["rated"] else None) if s else dict(apps=0, goals=0, assists=0, rating=None)
            out.append(j)
        lu, bn = P.user_side(db.squad(self.con, info["club_id"]), P.get_prefs(self.con))
        ex = P.side_extras(db.squad(self.con, info["club_id"]), P.get_prefs(self.con))
        for j in out:
            j["cap"] = j["id"] == ex["captain"]
        return dict(captain=ex["captain"], players=out, prefs=P.get_prefs(self.con), formations=list(P.FORMATIONS), slots=P.FORMATIONS,
                    xi=[p["id"] for _, p in lu], xi_slots=[s for s, _ in lu], bench=[p["id"] for p in bn],
                    roles={k: [list(x) for x in v] for k, v in P.ROLES.items()}, plans=P.get_plans(self.con),
                    plan_groups={k: v[0] for k, v in P.PLAN_GROUPS.items()})

    def set_prefs(self, b):
        return P.set_prefs(self.con, **{k: b[k] for k in b if k in P.DEFAULT_PREFS})

    # ---------- market
    def market_meta(self):
        info = self.info()
        w = db.open_world(self.world)
        lg = [dict(r) for r in w.execute("SELECT id,name_ar,country,tier FROM leagues ORDER BY country,tier")]
        names = {r[0]: r[1] for r in w.execute("SELECT id,name_ar FROM clubs")}
        by = {}
        for cid, lid in self.con.execute("SELECT club_id,league_id FROM club_season WHERE season=?", (info["season"],)):
            by.setdefault(lid, []).append(dict(id=cid, name=names.get(cid, str(cid))))
        for l in lg:
            l["clubs"] = sorted(by.get(l["id"], []), key=lambda c: c["name"])
        return dict(leagues=lg)

    def market(self, q):
        """Every player in the game that matches the form (no result limit). Unset filters mean 'all'."""
        info = self.info()
        user, season = info["club_id"], info["season"]
        grp, text = q.get("grp", "ALL"), q.get("q", "").strip()
        omin, omax = int(q.get("omin") or 0), int(q.get("omax") or 99)
        amin, amax = int(q.get("amin") or 0), int(q.get("amax") or 99)
        lid, club = int(q.get("league") or 0), int(q.get("club") or 0)
        sql = "SELECT * FROM v_player WHERE (club_id IS NULL OR (club_id>0 AND club_id<>?)) AND ovr>=? AND ovr<=?"
        args = [user, omin, omax]
        if club:
            sql += " AND club_id=?"
            args.append(club)
        elif lid:
            sql += " AND club_id IN (SELECT club_id FROM club_season WHERE season=? AND league_id=?)"
            args += [season, lid]
        if grp != "ALL":
            sql += " AND pos IN (%s)" % ",".join("?" * len(GRP_POS[grp]))
            args += GRP_POS[grp]
        if text:
            from engine.names_ar import normalize
            t = normalize(text)
            sql += " AND search >= ? AND search < ?"
            args += [t, t + "\uffff"]
        sql += " ORDER BY ovr DESC, id"
        names, out = {}, []
        for r in self.con.execute(sql, args):
            r = dict(r)
            age = season - int(r["birth_date"][:4])
            if age < amin or age > amax:
                continue
            j = self.pjson(r, own=False)
            if r["club_id"] not in names:
                names[r["club_id"]] = self.cname(r["club_id"]) if r["club_id"] else "بلا نادٍ"
            j.update(club=names[r["club_id"]], club_id=r["club_id"])
            out.append(j)
        return dict(players=out)

    def market_est(self, q):
        pid = int(q["id"])
        r = self.get_player(pid)
        ctx = N.build_context(self.con, "buy" if r["club_id"] else "free_agent", pid, self.info()["club_id"],
                              difficulty=P.get_setting(self.con, "difficulty", "realistic"))
        est = N.market_estimate(ctx)
        return dict(vlow=est["low"], vhigh=est["high"], conf=est["confidence"])

    # ---------- negotiation
    def _nview(self, st, extra=None):
        v = N.public_view(st)
        p = self.get_player(st["ctx"]["player"]["id"])
        v.update(player=dict(id=p["id"], name=p["name_ar"], pos=p["pos"], age=st["ctx"]["player"]["age"], ovr=p["ovr"],
                             club=self.cname(p["club_id"]) if p["club_id"] else "بلا نادٍ", wage=p["wage"]),
                 budget=N.get_finance(self.con, self.info()["club_id"])["transfer_budget"], extra=extra or {})
        if st["kind"] == "sell":
            v["offer"] = int(st.get("current_offer") or 0)
            v["buyer"] = self.cname(st["ctx"]["buyer"]["club_id"])
            v["player"]["club"] = self.cname(self.info()["club_id"])
        if st["stage"] in ("confirm",) or st["status"] in ("agreed", "done"):
            v["impact"] = N.budget_impact(st)
        return v

    def neg_start(self, kind, pid):
        user = self.info()["club_id"]
        p = self.get_player(pid)
        if kind == "buy" and not p["club_id"]:
            kind = "free_agent"
        for r in self.con.execute("SELECT id,state FROM negotiation WHERE status='active' AND player_id=?", (pid,)):
            st = N.from_json(r[1])
            if st["kind"] == kind:
                return self._nview(st, N.inquire(st) if st["stage"] == "inquiry" else {})
        wopen, wleft = P.window(self.info()["cur_date"])
        if kind in ("buy", "loan") and not wopen:
            return dict(error="نافذة الانتقالات مغلقة (تفتح من 1 يونيو إلى 31 أغسطس ومن 1 إلى 31 يناير)")
        ctx = N.build_context(self.con, kind, pid, user, difficulty=P.get_setting(self.con, "difficulty", "realistic"),
                              scouting=P.get_scouting(self.con), window_open=wopen or kind == "free_agent", window_days_left=wleft or 30)
        st = N.new_negotiation(ctx)
        inq = N.inquire(st)
        N.save(self.con, st)
        return self._nview(st, inq)

    def neg_act(self, nid, act, offer=None):
        st = N.load(self.con, nid)
        resp = None
        try:
            if act == "club":
                resp = N.submit_club_offer(st, offer)
            elif act == "contract":
                resp = N.submit_contract_offer(st, offer)
            elif act == "counter":
                resp = N.accept_counter(st)
            elif act in ("accept", "reject", "sellcounter"):
                resp = N.respond_incoming(st, "counter" if act == "sellcounter" else act, int(offer) if offer else None)
            elif act == "confirm":
                N.confirm(st)
                st = N.apply_deal(self.con, st)
                resp = dict(response="done")
            elif act == "walk":
                N.walk_away(st)
                resp = dict(response="walked")
        except N.NegotiationError as e:
            return dict(error=str(e), view=self._nview(st))
        N.save(self.con, st)
        return dict(resp=resp, view=self._nview(st))

    def neg_list(self):
        out = []
        for r in self.con.execute("SELECT id,state FROM negotiation WHERE status IN ('active','agreed') ORDER BY id DESC"):
            out.append(self._nview(N.from_json(r[1])))
        return dict(items=out)

    def _on_loan(self, pid):
        r = self.con.execute("SELECT terms FROM deal_terms WHERE player_id=?", (pid,)).fetchone() if self.con.execute("SELECT 1 FROM sqlite_master WHERE name='deal_terms'").fetchone() else None
        return bool(r and json.loads(r[0]).get("loan_from"))

    def renew(self, pid):
        user = self.info()["club_id"]
        r = self.con.execute("SELECT terms FROM deal_terms WHERE player_id=?", (pid,)).fetchone()
        if r and json.loads(r[0]).get("loan_from") and self.get_player(pid)["club_id"] == user:
            return dict(error="اللاعب معار من ناديه الأصلي ويعود نهاية الموسم — لا يمكن تجديد عقده")
        ctx = N.build_context(self.con, "renewal", pid, user, difficulty=P.get_setting(self.con, "difficulty", "realistic"))
        st = N.new_negotiation(ctx)
        N.save(self.con, st)
        return self._nview(st, N.inquire(st))

    def comp_name(self, lid):
        if lid < 1000:
            return None
        r = self.con.execute("SELECT name FROM comp_info WHERE league_id=? ORDER BY season DESC", (lid,)).fetchone()
        return r[0] if r else None

    # ---------- competitions / calendar
    def league(self, lid=None, rnd=None):
        info = self.info()
        season = info["season"]
        lid = int(lid) if lid else J.league_of(self.con, info["club_id"])
        tbl = S.table(self.con, season, lid)
        rows = [dict(pos=i + 1, club=self.cname(r["club_id"]), id=r["club_id"], p=r["p"], w=r["w"], d=r["d"], l=r["l"], gf=r["gf"], ga=r["ga"],
                     gd=r["gf"] - r["ga"], pts=r["pts"], me=r["club_id"] == info["club_id"]) for i, r in enumerate(tbl)]
        maxr = self.con.execute("SELECT MAX(round) FROM fixtures WHERE season=? AND league_id=?", (season, lid)).fetchone()[0]
        cur = self.con.execute("SELECT COALESCE(MIN(round),?) FROM fixtures WHERE season=? AND league_id=? AND played=0", (maxr, season, lid)).fetchone()[0]
        rnd = int(rnd) if rnd else cur
        fx = [dict(home=self.cname(r["home_id"]), away=self.cname(r["away_id"]), hg=r["hg"], ag=r["ag"], date=r["date"], me=info["club_id"] in (r["home_id"], r["away_id"]))
              for r in self.con.execute("SELECT f.*,r.hg,r.ag FROM fixtures f LEFT JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=? AND f.round=?", (season, lid, rnd))]
        scorers = [dict(name=(self.get_player(r["player_id"]) or {}).get("name_ar", "?"), club=self.cname(r["club_id"]), goals=r["goals"], assists=r["assists"])
                   for r in self.con.execute("SELECT s.* FROM player_season_stats s JOIN club_season c ON c.club_id=s.club_id AND c.season=s.season "
                                             "WHERE s.season=? AND c.league_id=? AND s.goals>0 ORDER BY s.goals DESC, s.assists DESC LIMIT 10", (season, lid))]
        leagues = [dict(id=r["id"], name=r["name_ar"] or r["name"], tier=r["tier"], country=r["country"]) for r in self.con.execute("SELECT * FROM world.leagues")]
        return dict(table=rows, round=rnd, rounds=maxr, fixtures=fx, scorers=scorers, league_id=lid, leagues=leagues)

    def cups(self):
        info = self.info()
        me = self.cname(info["club_id"])
        out, merged = [], set()
        rows = self.con.execute("SELECT league_id,name,comp FROM comp_info WHERE season=? ORDER BY comp,league_id", (info["season"],)).fetchall()
        for ci in rows:
            lid = ci["league_id"]
            if ci["comp"] == "euro" and lid in {comps.EURO[k] for k in comps.CFG}:
                if any(r["comp"] == "euro_l" and comps.EURO[comps.KEY_OF_LP[r["league_id"]]] == lid for r in rows) or \
                   any(r["comp"] == "euro_g" and r["league_id"] - comps.GROUP_BASE == (0 if lid == comps.EURO["CL"] else 1) for r in rows):
                    continue                                  # shown inside its league-phase / (old saves) group-stage entry
            v = comps.view(self.con, lid)
            kind, name, lp, drawn, ddate = ci["comp"], ci["name"], None, True, None
            tab, mine, rounds = [], [], v["rounds"]
            if kind == "euro_l":
                key = comps.KEY_OF_LP[lid]
                cfg = comps.CFG[key]
                drawn = comps.draw_open(self.con, info["season"], lid, info["cur_date"])
                ddate = str(comps.draw_date(self.con, info["season"], lid))
                name = comps.EURO_NAME[key]
                lp = dict(direct=cfg["direct"], po=cfg["po"][1])
                tab = [dict(x, club=self.cname(x["club_id"]), me=x["club_id"] == info["club_id"]) for x in v.get("table", [])]
                if drawn:
                    mine = [dict(round=rd["round"], date=f["date"], home=f["home"] == info["club_id"], opp=self.cname(f["away"] if f["home"] == info["club_id"] else f["home"]), hg=f["hg"], ag=f["ag"])
                            for rd in v["rounds"] for f in rd["fixtures"] if info["club_id"] in (f["home"], f["away"])]
                kv = comps.view(self.con, comps.EURO[key])
                rounds = kv["rounds"] if kv else []
                kind = "euro_l"
            if kind == "euro_g":                              # old saves: one entry = groups + the knockout that follows
                gk = comps.EURO["CL"] if lid == comps.GROUP_BASE else comps.EURO["EL"]
                kv = comps.view(self.con, gk)
                rounds = kv["rounds"] if kv else []
                name = comps.EURO_NAME["CL" if lid == comps.GROUP_BASE else "EL"]
            for rd in rounds:
                for f in rd["fixtures"]:
                    f["home"], f["away"] = self.cname(f["home"]), self.cname(f["away"])
                    f["winner"] = self.cname(f["winner"]) if f["winner"] else None
            grp = [[dict(x, club=self.cname(x["club_id"]), me=x["club_id"] == info["club_id"]) for x in t] for t in v.get("groups", [])]
            out.append(dict(id=lid, name=name, kind=kind, rounds=rounds, groups=grp, table=tab, mine=mine, drawn=drawn, draw_date=ddate, lp=lp))
        hon = [dict(season=r[0], comp=r[1], text=r[2], won=r[3]) for r in self.con.execute("SELECT season,comp_name,result,won FROM club_honours ORDER BY season DESC")]
        return dict(items=out, honours=hon, status=[dict(comp=a, text=b, won=c) for a, b, c in comps.user_status(self.con, info["club_id"], info["season"])])

    def calendar(self):
        info = self.info()
        user = info["club_id"]
        out = []
        for r in self.con.execute("SELECT f.*,r.hg,r.ag FROM fixtures f LEFT JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND (f.home_id=? OR f.away_id=?) ORDER BY f.date", (info["season"], user, user)):
            if r["comp"] == "euro_l" and not comps.draw_open(self.con, info["season"], r["league_id"], info["cur_date"]):
                continue
            home = r["home_id"] == user
            opp = r["away_id"] if home else r["home_id"]
            res = None
            if r["played"]:
                m, t = (r["hg"], r["ag"]) if home else (r["ag"], r["hg"])
                res = dict(score=f"{r['hg']} - {r['ag']}", out="w" if m > t else "d" if m == t else "l")
            out.append(dict(comp=self.comp_name(r["league_id"]), date=r["date"], round=r["round"], home=home, opp=self.cname(opp), result=res))
        return dict(items=out, today=info["cur_date"])

    # ---------- match / days
    def day_quick(self):
        sm = S.advance_matchday(self.con)
        return self._after_day(sm)

    def _after_day(self, sm):
        if sm is None:
            return dict(finished=True, home=self.home())
        P.post_day(self.con, sm)
        comps.advance(self.con)
        NW.after_day(self.con, sm["date"])
        P.expire_incoming(self.con)
        LS.generate_loans(self.con)
        P.generate_incoming(self.con)
        J.generate_offers(self.con)
        self.cm.autosave(self.con)
        return dict(summary=self._summary(sm), home=self.home(), trophy=self._trophy(sm))

    def _trophy(self, sm):
        """A title won today (cup/European final, or the league clinched mathematically) → celebration."""
        u = sm.get("user") if sm else None
        if not u:
            return None
        info = self.info()
        user = info["club_id"]
        f = self.con.execute("SELECT * FROM fixtures WHERE id=?", (u["fixture_id"],)).fetchone()
        if f["comp"] in ("cup", "euro"):
            ci = self.con.execute("SELECT name,rounds FROM comp_info WHERE season=? AND league_id=?", (info["season"], f["league_id"])).fetchone()
            if ci and f["round"] == ci["rounds"] and comps.winner_of(self.con, f) == user:
                return dict(kind=f["comp"], name=ci["name"])
        elif f["comp"] == "league":
            key = f"clinch_{info['season']}"
            if P.get_setting(self.con, key, False):
                return None
            tb = S.table(self.con, info["season"], f["league_id"])
            if len(tb) > 1 and tb[0]["club_id"] == user:
                left = {r["club_id"]: 2 * (len(tb) - 1) - r["p"] for r in tb}
                if tb[0]["pts"] > max(r["pts"] + 3 * left[r["club_id"]] for r in tb[1:]):
                    P.put_setting(self.con, key, True)
                    return dict(kind="league", name=self.comp_name(f["league_id"]) or "الدوري")
        return None

    def _summary(self, sm):
        if not sm.get("user"):
            return dict(date=sm["date"])
        u = sm["user"]
        return dict(date=sm["date"], home=self.cname(u["home"]), away=self.cname(u["away"]), score=list(u["score"]), fid=u["fixture_id"])

    def match_start(self):
        fx = P.next_user_fixture(self.con)
        if fx is None:
            return dict(error="لا توجد مباراة قادمة")
        # make sure all earlier dates are processed (should be none) - the user's fixture date is the next date
        if fx["date"] != S.next_date(self.con):
            sm = S.advance_matchday(self.con)
            self._after_day(sm)
        self.live = P.start_live(self.con)
        return self.match_state()

    def _side_view(self, ms, i):
        s = ms.S[i]
        return dict(club=self.cname(s.club_id), goals=s.goals, subs=s.subs,
                    on=[dict(id=x["p"]["id"], name=x["p"].get("name_ar"), slot=x["slot"], pos=x["p"]["pos"], ovr=x["p"]["ovr"], fit=x["p"]["fitness"]) for x in s.on],
                    bench=[dict(id=b["id"], name=b.get("name_ar"), pos=b["pos"], ovr=b["ovr"]) for b in s.bench],
                    tactics=dict(s.tactics), stats=dict(s.stats, xg=round(s.stats["xg"], 2)), vacant=len(getattr(s, "vacant", [])))

    def match_state(self, new_from=0):
        ms, meta = self.live
        names = {}
        for s in ms.S:
            for x in s.all.values():
                names[x["p"]["id"]] = x["p"].get("name_ar")
        ev = [dict(e, name=names.get(e["player_id"]), name2=names.get(e["player2_id"]), side=0 if e["club_id"] == ms.S[0].club_id else 1) for e in ms.events[new_from:]]
        fx = meta.get("fixture") or {}
        lid = fx.get("league_id") if isinstance(fx, dict) else None
        comp = None
        if lid:
            comp = self.comp_name(lid) or (self.con.execute("SELECT COALESCE(name_ar,name) FROM world.leagues WHERE id=?", (lid,)).fetchone() or [None])[0]
        return dict(derby=meta.get("derby"), style=ms.style, venue=self.venue(ms.S[0].club_id), comp=comp, round=fx.get("round") if isinstance(fx, dict) else None, minute=ms.minute, finished=ms.finished, half=ms.at_half_time, score=list(ms.score()), side=meta["side"],
                    sides=[self._side_view(ms, 0), self._side_view(ms, 1)], events=ev, n_events=len(ms.events),
                    max_subs=ms.cfg["max_subs"], formations=list(P.FORMATIONS), **self._ko_state(ms, meta))

    def _ko_state(self, ms, meta):
        ko = meta.get("ko")
        if not ko:
            return dict(ko=None)
        d = dict(ko=dict(leg=ko["leg"], prev=list(ko["prev"])), et=ms.et, need_et=ms.needs_extra(), need_pens=ms.needs_pens(), pens=ms.shoot)
        if d["need_pens"] or ms.shoot:
            i = meta["side"]
            d["pen_default"] = [dict(id=p["id"], name=p.get("name_ar"), pos=p["pos"], pen=int(ms._pen_skill(p))) for p in ms.pen_order(i)]
        return d

    def match_advance(self, b):
        ms, meta = self.live
        n0 = len(ms.events)
        mode = b.get("mode", "event")
        if mode == "event":
            ms.advance(stop_on_event=True)
        elif mode == "half":
            hi = 120 if ms.et else 90
            ms.advance(until=45 if ms.minute < 45 else hi)
        elif mode == "end":
            ms.advance()
        else:
            ms.advance(until=min(120 if ms.et else 90, ms.minute + int(b.get("minutes", 5))))
        return self.match_state(int(b.get("from", n0)))

    def match_act(self, b):
        ms, meta = self.live
        side, a = meta["side"], b["act"]
        r = "ok"
        if a == "sub":
            r = ms.substitute(side, int(b["out"]), int(b["in"]))
        elif a == "tactics":
            ms.set_tactics(side, b.get("mentality"), b.get("pressing"), b.get("tempo"), b.get("line"))
        elif a == "talk":
            ms.team_talk(side, b.get("kind"))
        elif a == "formation":
            r = ms.set_formation(side, b["formation"])
        elif a == "fill":
            r = ms.fill_vacancy(side, int(b["in"]))
        elif a == "et":
            r = "ok" if ms.start_extra_time() else "no"
        elif a == "pens":
            if ms.needs_pens():
                orders = [None, None]
                orders[side] = [int(x) for x in b.get("order", [])]
                ms.shootout(orders)
        st = self.match_state(int(b.get("from", len(ms.events))))
        st["result"] = r
        return st

    def match_commit(self):
        ms, meta = self.live
        ms.finish()                              # no-op when already played out; completes extra time / shoot-out if skipped
        res = ms.result()
        sm = P.finish_day(self.con, meta["fixture"]["id"], res)
        self.live = None
        out = self._after_day(sm)
        fid = meta["fixture"]["id"]
        ts = [json.loads(r[0]) for r in self.con.execute("SELECT stats FROM match_team_stats WHERE fixture_id=? ORDER BY rowid", (fid,))] if False else res["team_stats"]
        players = sorted(res["players"], key=lambda p: -p["rating"])[:5]
        pn = {p["player_id"]: (self.get_player(p["player_id"]) or {}).get("name_ar", "?") for p in players}
        ko = meta.get("ko")
        pn_ = res.get("pens")
        out["report"] = dict(et=bool(res.get("extra_time")), pens=dict(score=pn_["score"], winner=pn_["winner_side"]) if pn_ else None,
                             agg=[res["score"][0] + ko["prev"][0], res["score"][1] + ko["prev"][1]] if ko and ko["leg"] == 2 else None, score=list(res["score"]), home=self.cname(meta["fixture"]["home_id"]), away=self.cname(meta["fixture"]["away_id"]),
                             team_stats=res["team_stats"], top=[dict(name=pn[p["player_id"]], rating=p["rating"], goals=p["goals"], assists=p["assists"]) for p in players],
                             motm=(self.get_player(res["motm"]) or {}).get("name_ar"))
        return out

    # ---------- season end / archive
    def season_end(self):
        if S.next_date(self.con) is not None:
            return dict(error="الموسم لم ينتهِ بعد")
        info = self.info()
        goals = P.season_goals(self.con)
        lid = J.league_of(self.con, info["club_id"])
        scorers = [dict(name=r[0], club=self.cname(r[1]), goals=r[2], assists=r[3]) for r in self.con.execute(
            "SELECT COALESCE(p.name_ar,p.name), s.club_id, s.goals, s.assists FROM player_season_stats s JOIN v_player p ON p.id=s.player_id "
            "WHERE s.season=? AND s.club_id IN (SELECT club_id FROM standings WHERE season=? AND league_id=?) ORDER BY s.goals DESC, s.assists DESC LIMIT 5",
            (info["season"], info["season"], lid))]
        best = [dict(name=r[0], club=self.cname(r[1]), rating=round(r[2], 2)) for r in self.con.execute(
            "SELECT COALESCE(p.name_ar,p.name), s.club_id, s.rating_sum/s.rated FROM player_season_stats s JOIN v_player p ON p.id=s.player_id "
            "WHERE s.season=? AND s.rated>=15 AND s.club_id IN (SELECT club_id FROM standings WHERE season=? AND league_id=?) ORDER BY 3 DESC LIMIT 3",
            (info["season"], info["season"], lid))]
        tb = S.table(self.con, info["season"], lid)
        champ = self.cname(tb[0]["club_id"]) if tb else None
        st = comps.user_status(self.con, info["club_id"], info["season"])
        cup_won = any(w and "كأس" in n for n, _, w in st)
        euro_won = any(w and ("أوروبا" in n or "الأوروبي" in n) for n, _, w in st)
        pos = next((i + 1 for i, r in enumerate(tb) if r["club_id"] == info["club_id"]), None)
        out = P.end_of_season(self.con)
        for k in range(3):                      # the new window opens with a burst of interest in listed players
            LS.generate_loans(self.con, salt=f"b{k}")
            P.generate_incoming(self.con, salt=f"b{k}")
        rewards = P.apply_rewards(self.con, goals, champion=(pos == 1), cup_won=cup_won, euro_won=euro_won)
        self.cm.autosave(self.con, backup=True)
        arch = S.club_archive(self.con)
        return dict(done=out, last=arch[0] if arch else None, honours=self.cups()["honours"][:6], home=self.home(),
                    scorers=scorers, best=best, champion_name=champ, goals=goals, rewards=rewards, cup_won=cup_won, euro_won=euro_won)

    def goals(self):
        return dict(items=P.season_goals(self.con))

    def player_full(self, pid):
        p = self.get_player(pid)
        info = self.info()
        own = p["club_id"] == info["club_id"]
        j = self.pjson(p, detail=True, own=own)
        j["club"] = self.cname(p["club_id"]) if p["club_id"] else "بلا نادٍ"
        j["nat"], j["foot"], j["height"], j["weight"] = p["nationality"], p["foot"], p["height"], p["weight"]
        self.con.execute("CREATE TABLE IF NOT EXISTS inj_log(season INTEGER, player_id INTEGER, date TEXT, days INTEGER, cause TEXT)")
        j["injuries"] = [dict(date=r[0], days=r[1], cause=r[2]) for r in self.con.execute(
            "SELECT date,days,cause FROM inj_log WHERE season=? AND player_id=? ORDER BY date DESC", (info["season"], pid))]
        st = self.con.execute("SELECT apps,minutes,goals,assists,yc,rc,rating_sum,rated FROM player_season_stats WHERE season=? AND player_id=?", (info["season"], pid)).fetchone()
        j["season_stats"] = dict(apps=st[0], minutes=st[1], goals=st[2], assists=st[3], yc=st[4], rc=st[5], rating=round(st[6] / st[7], 2) if st[7] else None) if st else None
        return j

    def archive(self):
        return dict(items=S.club_archive(self.con))

    # ---------- jobs
    def offers(self):
        return dict(items=[dict(id=o["id"], club=o["payload"]["club"], objective=o["payload"]["objective"], wage=o["payload"]["weekly_wage"],
                                years=o["payload"]["length_years"], expires=o["expires"]) for o in J.pending_offers(self.con)])

    def offer_act(self, oid, act):
        if act == "compare":
            return J.compare(self.con, oid)
        if act == "decline":
            J.decline_offer(self.con, oid)
            return dict(ok=True)
        if act == "accept":
            r = J.accept_offer(self.con, oid)
            self.cm.autosave(self.con, backup=True)
            return dict(ok=True, home=self.home(), **r)

    def presets(self, b):
        try:
            a = (b or {}).get("act", "list")
            if a == "save":
                P.save_preset(self.con, b.get("name"), b.get("id"))
            elif a == "apply":
                P.apply_preset(self.con, int(b["id"]))
            elif a == "delete":
                P.delete_preset(self.con, int(b["id"]))
            elif a == "default":
                P.default_preset(self.con, int(b["id"]))
            return dict(presets=P.get_presets(self.con), prefs=P.get_prefs(self.con))
        except ValueError as e:
            return dict(error=str(e))

    def list_get(self):
        info = self.info()
        ls = LS.get(self.con)
        pl = []
        for p in sorted(db.squad(self.con, info["club_id"]), key=lambda p: -p["ovr"]):
            l = ls.get(str(p["id"]), {})
            pl.append(dict(id=p["id"], name=p.get("name_ar") or p["name"], pos=p["pos"], age=info["season"] - int(p["birth_date"][:4]), ovr=p["ovr"], value=p["value"],
                           kind=l.get("kind"), price=l.get("price")))
        return dict(players=pl, loan_offers=LS.loan_offers(self.con), loaned=LS.loaned_out(self.con), window=P.window(info["cur_date"])[0], max=LS.MAX_LISTED)

    def list_set(self, b):
        try:
            LS.set_listing(self.con, int(b["pid"]), b.get("kind"), b.get("price"))
            return self.list_get()
        except ValueError as e:
            return dict(error=str(e))

    def loan_act(self, b):
        try:
            LS.act_loan(self.con, int(b["id"]), b["act"])
            return self.list_get()
        except ValueError as e:
            return dict(error=str(e))

    def academy_get(self):
        from engine import academy as AC
        info = self.info()
        rows = []
        for p in AC.members(self.con):
            j = self.pjson(p)
            j["can_promote"] = j["age"] > 17
            rows.append(j)
        rows.sort(key=lambda x: (-x["pot"], -x["ovr"]))
        wo = P.window(info["cur_date"])[0]
        return dict(players=rows, window=wo)

    def academy_promote(self, b):
        from engine import academy as AC
        try:
            AC.promote(self.con, int(b["id"]))
        except ValueError as e:
            return dict(error=str(e))
        return dict(ok=True)

    def dev_player(self, pid, plan=None):
        return DV.info_for(self.con, pid, plan)

    def dev_plan(self, b):
        try:
            return DV.set_plan(self.con, int(b["player_id"]), b.get("plan"), b.get("intensity"))
        except ValueError as e:
            return dict(error=str(e))

    def dev_period(self, b):
        try:
            return dict(period=DV.set_period(self.con, b["weeks"]))
        except ValueError as e:
            return dict(error=str(e))

    def plan(self, b):
        P.set_plan(self.con, int(b["pid"]), b.get("group"))
        return dict(plans=P.get_plans(self.con))

    def training(self, b=None):
        if b:
            P.set_training(self.con, b.get("focus"), b.get("intensity"))
            if "scouting" in b:
                P.set_scouting(self.con, b["scouting"])
        return dict(training=P.get_training(self.con), scouting=P.get_scouting(self.con), scout_cost=P.SCOUT_COST)

    def photo_set(self, b):
        import base64
        data = base64.b64decode(b["data"].split(",")[-1])
        try:
            M.set_photo(self.con, self.saves, data, declared_name=b.get("name"))
        except M.ManagerError as e:
            return dict(error=str(e))
        self.cm.autosave(self.con)
        return dict(ok=True, version=M.get_profile(self.con)["photo_version"])

    def photo_remove(self):
        M.remove_photo(self.con, self.saves)
        return dict(ok=True)

    def set_setting(self, key, val):
        if key == "difficulty" and val in N.DIFFICULTIES:
            P.put_setting(self.con, key, val)
        return dict(ok=True)

    def player_detail(self, pid):
        p = self.get_player(pid)
        info = self.info()
        own = p["club_id"] == info["club_id"]
        j = self.pjson(p, detail=own, own=own)
        j["club"] = self.cname(p["club_id"]) if p["club_id"] else "بلا نادٍ"
        j["nat"], j["foot"], j["height"], j["weight"] = p["nationality"], p["foot"], p["height"], p["weight"]
        return j


def make_handler(game):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store" if ctype.startswith("application/json") else "max-age=3600")
            self.end_headers()
            self.wfile.write(body)

        def _static(self, path):
            path = path.lstrip("/") or "index.html"
            fp = os.path.normpath(os.path.join(game.ui, path))
            if not fp.startswith(os.path.normpath(game.ui)) or not os.path.isfile(fp):
                return self._send(404, b"not found", "text/plain")
            ct = mimetypes.guess_type(fp)[0] or "application/octet-stream"
            if fp.endswith(".js"):
                ct = "text/javascript; charset=utf-8"
            elif fp.endswith(".css"):
                ct = "text/css; charset=utf-8"
            elif fp.endswith(".html"):
                ct = "text/html; charset=utf-8"
            self._send(200, open(fp, "rb").read(), ct)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path.startswith("/api/"):
                return self._api(u.path[5:], {k: v[0] for k, v in parse_qs(u.query).items()}, {})
            if u.path == "/photo.jpg":
                with game.lock:
                    ph = M.photo_paths(game.con, game.saves) if game.con else {}
                if ph.get("has_photo"):
                    data = open(ph["thumb"], "rb").read()
                    self.send_response(200); self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                    return
                self.send_response(404); self.end_headers(); return
            self._static(u.path)

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = {}
            self._api(u.path[5:], {k: v[0] for k, v in parse_qs(u.query).items()}, body)

        def _api(self, ep, q, b):
            with game.lock:
                if game.shutdown_timer:
                    game.shutdown_timer.cancel()
                    game.shutdown_timer = None
                try:
                    out = route(game, ep, q, b)
                    self._send(200, out)
                except Exception as e:  # report the problem to the UI instead of dying
                    traceback.print_exc()
                    self._send(200, dict(error=f"{type(e).__name__}: {e}"))
    return H


def route(g, ep, q, b):
    if ep == "boot":
        return g.boot()
    if ep == "bye":
        def _quit():
            with g.lock:
                g.close()
            os._exit(0)
        g.shutdown_timer = threading.Timer(4.0, _quit)
        g.shutdown_timer.start()
        return dict(ok=True)
    if ep == "career/new":
        return g.new_career(b["club_id"], b.get("name", ""))
    if ep == "career/open":
        return g.open_career(b["id"])
    if ep == "career/delete":
        if g.cid == b["id"]:
            g.close()
        g.cm.delete(b["id"], confirmed=bool(b.get("confirm")))
        return dict(ok=True, careers=g.cm.list_careers())
    if ep == "career/close":
        g.close()
        return g.boot()
    if g.con is None:
        return dict(error="no career open")
    table = {
        "home": lambda: g.home(), "save": lambda: g.save(), "squad": lambda: g.squad(),
        "prefs": lambda: g.set_prefs(b), "market": lambda: g.market(q), "market/meta": lambda: g.market_meta(), "market/est": lambda: g.market_est(q),
        "player": lambda: g.player_detail(int(q["id"])),
        "neg/start": lambda: g.neg_start(b["kind"], int(b["player_id"])), "neg/act": lambda: g.neg_act(int(b["id"]), b["act"], b.get("offer")),
        "neg/list": lambda: g.neg_list(), "neg/renew": lambda: g.renew(int(b["player_id"])),
        "league": lambda: g.league(q.get("lid"), q.get("round")), "calendar": lambda: g.calendar(),
        "day/quick": lambda: g.day_quick(), "match/start": lambda: g.match_start(), "match/state": lambda: g.match_state(),
        "match/advance": lambda: g.match_advance(b), "match/act": lambda: g.match_act(b), "match/commit": lambda: g.match_commit(),
        "season/end": lambda: g.season_end(), "archive": lambda: g.archive(),
        "offers": lambda: g.offers(), "offer/act": lambda: g.offer_act(int(b["id"]), b["act"]),
        "cups": lambda: g.cups(), "goals": lambda: g.goals(), "player/full": lambda: g.player_full(int(b["id"])), "plan": lambda: g.plan(b), "presets": lambda: g.presets(b), "list/get": lambda: g.list_get(), "list/set": lambda: g.list_set(b), "loanoffer": lambda: g.loan_act(b), "academy": lambda: g.academy_get(), "academy/promote": lambda: g.academy_promote(b), "dev/overview": lambda: DV.overview(g.con), "dev/player": lambda: g.dev_player(int(b["id"]), b.get("plan")), "dev/plan": lambda: g.dev_plan(b), "dev/period": lambda: g.dev_period(b), "training": lambda: g.training(b or None), "photo/set": lambda: g.photo_set(b), "photo/remove": lambda: g.photo_remove(),
        "setting": lambda: g.set_setting(b["key"], b["value"]), "news": lambda: dict(items=g.news()), "feed": lambda: g.feed(b),
    }
    if ep not in table:
        return dict(error="unknown endpoint " + ep)
    return table[ep]()


def serve(saves_dir, world_path, ui_dir, port=0):
    game = Game(saves_dir, world_path, ui_dir)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(game))
    srv.daemon_threads = True
    return srv, game
