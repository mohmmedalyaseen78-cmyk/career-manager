"""World news feed: results, cup progress, leaders, scorers, champions, and the October awards
(Ballon d'Or, best goalkeeper, best young player: nominees first, the winner some days later).

The feed is stored in one table and pruned, so a long career never accumulates an unbounded history."""
import json
import random
from datetime import date as _d, timedelta

KEEP = 900          # newest items kept in the save
SQL = """
CREATE TABLE IF NOT EXISTS feed(id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', pri INTEGER NOT NULL DEFAULT 0, ref TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ix_feed_ref ON feed(ref) WHERE ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_feed_kind ON feed(kind, id DESC);
CREATE TABLE IF NOT EXISTS news_kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
AWARDS = (  # key, Arabic name, nominees date, winner date  (month-day, in the autumn that follows the season)
    ("young", "جائزة أفضل لاعب شاب", "10-08", "10-17"),
    ("gk", "جائزة أفضل حارس مرمى", "10-11", "10-21"),
    ("ballon", "الكرة الذهبية", "10-14", "10-27"),
)
KINDS = ("نتيجة", "كأس", "أوروبا", "ترتيب", "هدّافون", "جوائز", "بطولة")


def ensure(con):
    con.executescript(SQL)


def add(con, day, kind, title, body="", pri=0, ref=None):
    ensure(con)
    con.execute("INSERT OR IGNORE INTO feed(date,kind,title,body,pri,ref) VALUES(?,?,?,?,?,?)", (day, kind, title, body, pri, ref))


def page(con, before=None, limit=20, kind=None):
    ensure(con)
    sql, args = "SELECT id,date,kind,title,body,pri FROM feed WHERE 1=1", []
    if before:
        sql += " AND id<?"
        args.append(int(before))
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    rows = con.execute(sql + " ORDER BY id DESC LIMIT ?", args + [limit + 1]).fetchall()
    more = len(rows) > limit
    return [dict(id=r[0], date=r[1], kind=r[2], title=r[3], line=r[4], pri=r[5]) for r in rows[:limit]], more


def prune(con):
    n = con.execute("SELECT COUNT(*) FROM feed").fetchone()[0]
    if n > KEEP + 150:
        con.execute("DELETE FROM feed WHERE id <= (SELECT id FROM feed ORDER BY id DESC LIMIT 1 OFFSET ?)", (KEEP,))


# ------------------------------------------------------------------ helpers
def _l(name):
    return "ل" + (name[1:] if name.startswith("ال") else name)


def _b(name):
    return "ب" + name


def _cn(con, cid):
    r = con.execute("SELECT name_ar,name FROM world.clubs WHERE id=?", (cid,)).fetchone()
    return (r[0] or r[1]) if r else "—"


def _pn(con, pid):
    r = con.execute("SELECT COALESCE(name_ar,name) FROM v_player WHERE id=?", (pid,)).fetchone()
    return r[0] if r else "—"


def _ln(con, lid):
    r = con.execute("SELECT COALESCE(name_ar,name) FROM world.leagues WHERE id=?", (lid,)).fetchone()
    return r[0] if r else "الدوري"


# ------------------------------------------------------------------ daily generators
def draw_news(con, day):
    """European league-phase draws: announced 3 days before each competition's first match."""
    from . import comps
    info = con.execute("SELECT season,club_id FROM career_info").fetchone()
    season, user = info["season"], info["club_id"]
    for ci in con.execute("SELECT league_id,name FROM comp_info WHERE season=? AND comp='euro_l'", (season,)).fetchall():
        lid = ci["league_id"]
        key = f"drawn_{season}_{lid}"
        if con.execute("SELECT 1 FROM comp_kv WHERE key=?", (key,)).fetchone() or not comps.draw_open(con, season, lid, day):
            continue
        d = comps.draw_date(con, season, lid).isoformat()
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (key, "1"))
        nm = ci["name"].split(" — ")[0]
        fx = con.execute("SELECT home_id,away_id FROM fixtures WHERE season=? AND league_id=? AND (home_id=? OR away_id=?) ORDER BY round", (season, lid, user, user)).fetchall()
        if fx:
            hm = [_cn(con, r["away_id"]) for r in fx if r["home_id"] == user]
            aw = [_cn(con, r["home_id"]) for r in fx if r["away_id"] == user]
            add(con, d, "ناديك", f"قرعة {nm}: خصومك", f"على أرضك: {'، '.join(hm)}  ·  خارج أرضك: {'، '.join(aw)}", 2, f"draw{season}{lid}")
        add(con, d, "أوروبا", f"أُجريت قرعة {nm}", "تم تحديد خصوم كل الأندية في مرحلة الدوري", 1, f"drawg{season}{lid}")


def after_day(con, day):
    """Called after every processed matchday."""
    from . import comps, season as S
    ensure(con)
    info = con.execute("SELECT season,club_id FROM career_info").fetchone()
    season = info["season"]
    with con:
        draw_news(con, day)
    rows = con.execute("SELECT f.id,f.league_id,f.comp,f.round,f.home_id,f.away_id,f.season,r.hg,r.ag FROM fixtures f JOIN results r ON r.fixture_id=f.id "
                       "WHERE f.date=? AND f.played=1", (day,)).fetchall()
    with con:
        best = {}
        for f in rows:
            comp, lid = f["comp"], f["league_id"]
            if info["club_id"] in (f["home_id"], f["away_id"]):
                me_h = f["home_id"] == info["club_id"]
                gf, ga = (f["hg"], f["ag"]) if me_h else (f["ag"], f["hg"])
                opp = _cn(con, f["away_id"] if me_h else f["home_id"])
                nm = _ln(con, lid) if comp == "league" else (con.execute("SELECT name FROM comp_info WHERE season=? AND league_id=?", (season, lid)).fetchone() or [""])[0]
                add(con, day, "ناديك", (f"فوز على {opp}" if gf > ga else f"تعادل مع {opp}" if gf == ga else f"خسارة أمام {opp}"),
                    f"{nm} · {_cn(con, f['home_id'])} {f['hg']} - {f['ag']} {_cn(con, f['away_id'])}", 1, f"u{f['id']}")
            diff, tot = abs(f["hg"] - f["ag"]), f["hg"] + f["ag"]
            if comp in ("league", "euro_l", "euro_g"):
                sc = diff * 2 + tot
                if (diff >= 3 or tot >= 5) and sc > best.get(lid, (0,))[0]:
                    best[lid] = (sc, f)
                continue
            ci = con.execute("SELECT name,rounds,comp FROM comp_info WHERE season=? AND league_id=?", (season, lid)).fetchone()
            if ci is None:
                continue
            leg = comps.leg_of(ci["comp"], ci["rounds"], f["round"])
            if comp == "cup" and f["round"] < ci["rounds"] - 3:
                continue
            fx = con.execute("SELECT * FROM fixtures WHERE id=?", (f["id"],)).fetchone()
            w = comps.winner_of(con, fx)
            h, a = _cn(con, f["home_id"]), _cn(con, f["away_id"])
            line = f"{h} {f['hg']} - {f['ag']} {a}"
            if w is None:                                               # first leg of a European tie
                if diff >= 3 or tot >= 5:
                    add(con, day, "أوروبا", f"{_cn(con, f['hg'] > f['ag'] and f['home_id'] or f['away_id'])} يتفوق في الذهاب", f"{ci['name']} · {line}", 0, f"r{f['id']}")
                continue
            lo = f["away_id"] if w == f["home_id"] else f["home_id"]
            if f["round"] == ci["rounds"]:
                add(con, day, "بطولة", f"{_cn(con, w)} بطلاً {_l(ci['name'])}!", line, 3, f"r{f['id']}")
                continue
            lab = comps.stage_info(con, dict(season=season, league_id=lid, comp=ci["comp"], rounds=ci["rounds"]), min(f["round"] + 1, ci["rounds"]))[0]
            extra = ""
            if leg == 2:
                ko = comps.ko_info(con, fx)
                extra = f" (مجموع المباراتين {f['hg'] + ko['prev'][0]} - {f['ag'] + ko['prev'][1]})"
            pen = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"pens_{f['id']}",)).fetchone()
            if pen:
                extra += " بركلات الترجيح"
            add(con, day, "أوروبا" if comp == "euro" else "كأس", f"{_cn(con, w)} يتأهل إلى {lab} على حساب {_cn(con, lo)}",
                f"{ci['name']} · {line}{extra}", 0, f"r{f['id']}")
        for lid, (sc, f) in best.items():
            h, a = _cn(con, f["home_id"]), _cn(con, f["away_id"])
            lo = f["away_id"] if f["hg"] > f["ag"] else f["home_id"]
            big = abs(f["hg"] - f["ag"]) >= 3
            t = (f"{_cn(con, f['home_id'] if f['hg'] > f['ag'] else f['away_id'])} يكتسح {_cn(con, lo)}" if big else f"مباراة مجنونة بين {h} و{a}")
            nm = _ln(con, lid) if f["comp"] == "league" else con.execute("SELECT name FROM comp_info WHERE season=? AND league_id=?", (season, lid)).fetchone()[0]
            add(con, day, "نتيجة" if f["comp"] == "league" else "أوروبا", t, f"{nm} · {h} {f['hg']} - {f['ag']} {a}", 0, f"b{f['id']}")
        # every fifth league round: leaders and top scorers
        rounds = {f["round"] for f in rows if f["comp"] == "league"}
        if any(r % 5 == 0 for r in rounds):
            for lg in con.execute("SELECT DISTINCT league_id FROM fixtures WHERE date=? AND comp='league'", (day,)).fetchall():
                lid = lg[0]
                tb = S.table(con, season, lid)
                if tb and tb[0]["p"]:
                    add(con, day, "ترتيب", f"{_cn(con, tb[0]['club_id'])} يتصدر {_ln(con, lid)}", f"{tb[0]['pts']} نقطة بعد {tb[0]['p']} مباراة", 0, f"t{lid}_{day}")
                sc = con.execute("SELECT s.player_id,s.goals,s.club_id FROM player_season_stats s JOIN club_season cs ON cs.club_id=s.club_id AND cs.season=s.season "
                                 "WHERE s.season=? AND cs.league_id=? ORDER BY s.goals DESC LIMIT 1", (season, lid)).fetchone()
                if sc and sc["goals"] > 0:
                    add(con, day, "هدّافون", f"{_pn(con, sc['player_id'])} يتصدر هدافي {_ln(con, lid)}", f"{sc['goals']} أهداف مع {_cn(con, sc['club_id'])}", 0, f"s{lid}_{day}")
        awards_tick(con, day)
        prune(con)


# ------------------------------------------------------------------ season end
def season_end(con):
    """Call BEFORE the season rolls over: champions, and the three autumn awards from this season's numbers."""
    from . import comps, season as S
    ensure(con)
    info = con.execute("SELECT season,cur_date,seed,club_id FROM career_info").fetchone()
    season, day = info["season"], info["cur_date"]
    with con:
        for lg in con.execute("SELECT id,tier FROM world.leagues").fetchall():
            tb = S.table(con, season, lg["id"])
            if tb and tb[0]["p"]:
                add(con, day, "بطولة", f"{_cn(con, tb[0]['club_id'])} بطل {_ln(con, lg['id'])}", f"{tb[0]['pts']} نقطة" + ("" if lg["tier"] == 1 else " · يصعد إلى الدرجة الأولى"), 3 if lg["tier"] == 1 else 1, f"champ{season}_{lg['id']}")
        _compute_awards(con, season, info["seed"], info["club_id"])


def _compute_awards(con, season, seed, user):
    from . import comps, season as S
    rng = random.Random(f"{seed}:{season}:awards")
    champs, gat = set(), {}
    for lg in con.execute("SELECT id,tier FROM world.leagues").fetchall():
        tb = S.table(con, season, lg["id"])
        if tb and lg["tier"] == 1:
            champs.add(tb[0]["club_id"])
            avg = sum(r["ga"] for r in tb) / len(tb)
            for r in tb:
                gat[r["club_id"]] = avg - r["ga"]
    cl_win, cl_fin = None, set()
    f = con.execute("SELECT * FROM fixtures WHERE season=? AND league_id=2000 ORDER BY round DESC LIMIT 1", (season,)).fetchone()
    if f and f["played"]:
        cl_win = comps.winner_of(con, f)
        cl_fin = {f["home_id"], f["away_id"]}
    rows = con.execute("SELECT s.player_id pid,s.club_id cid,s.minutes mi,s.goals g,s.assists a,s.rating_sum rs,s.rated rd,p.pos,p.ovr,p.birth_date bd "
                       "FROM player_season_stats s JOIN v_player p ON p.id=s.player_id WHERE s.season=? AND s.minutes>=1200 AND p.club_id IS NOT NULL", (season,)).fetchall()
    cand = {"ballon": [], "gk": [], "young": []}
    for r in rows:
        avg = r["rs"] / r["rd"] if r["rd"] else 6.0
        age = season + 1 - int(r["bd"][:4]) - 1
        team = (4.0 if r["cid"] in champs else 0) + (6.0 if r["cid"] == cl_win else 3.0 if r["cid"] in cl_fin else 0)
        base = r["g"] * 1.0 + r["a"] * 0.7 + (avg - 6.0) * 14 + team + 0.15 * (r["ovr"] - 70) + rng.gauss(0, 1.5)
        if r["pos"] == "GK":
            cand["gk"].append((((avg - 6.0) * 18 + 0.12 * r["ovr"] + gat.get(r["cid"], 0) * 0.15 + (3 if r["cid"] in champs else 0) + (4 if r["cid"] == cl_win else 0) + rng.gauss(0, 1.2)), r, avg))
        else:
            cand["ballon"].append((base, r, avg))
            if age <= 21:
                cand["young"].append((base * 1.0 + 3.0 + rng.gauss(0, 1.0), r, avg))
    out = {}
    for key, name, nd, wd in AWARDS:
        top = sorted(cand[key], key=lambda x: -x[0])[:4]
        if len(top) < 2:
            continue
        noms = [dict(pid=r["pid"], cid=r["cid"], g=r["g"], a=r["a"], avg=round(avg, 2)) for _, r, avg in top]
        out[key] = dict(winner=noms[0], noms=rng.sample(noms, len(noms)), name=name, nd=f"{season + 1}-{nd}", wd=f"{season + 1}-{wd}", pub=[])
        if noms[0]["cid"] == user:
            con.execute("INSERT OR REPLACE INTO club_honours VALUES(?,?,?,?)", (season, f"{name} — {_pn(con, noms[0]['pid'])}", "فاز بها لاعب ناديك", 1))
    con.execute("INSERT OR REPLACE INTO news_kv VALUES(?,?)", (f"awards_{season + 1}", json.dumps(out)))


def awards_tick(con, day):
    """Publish nominees / winners whose date has arrived."""
    user = con.execute("SELECT club_id FROM career_info").fetchone()[0]
    for k, v in con.execute("SELECT key,value FROM news_kv WHERE key LIKE 'awards_%'").fetchall():
        d = json.loads(v)
        changed = False
        for key, a in d.items():
            if "n" not in a["pub"] and day >= a["nd"]:
                lines = []
                for x in a["noms"]:
                    mine = " ⭐ (من ناديك)" if x["cid"] == user else ""
                    st = f"{x['g']} هدفاً · {x['a']} صناعة · تقييم {x['avg']}" if key != "gk" else f"تقييم {x['avg']}"
                    lines.append(f"{_pn(con, x['pid'])} ({_cn(con, x['cid'])}){mine} — {st}")
                add(con, day, "جوائز", f"المرشحون {_l(a['name'])}", "\n".join(lines), 2, f"{k}_{key}_n")
                a["pub"].append("n")
                changed = True
            if "w" not in a["pub"] and "n" in a["pub"] and day >= a["wd"]:
                w = a["winner"]
                mine = w["cid"] == user
                add(con, day, "جوائز", f"{_pn(con, w['pid'])} يفوز {_b(a['name'])}" + (" — لاعب ناديك!" if mine else ""),
                    f"{_cn(con, w['cid'])}" + (f" · {w['g']} هدفاً و{w['a']} صناعة" if key != "gk" else "") + f" · تقييم {w['avg']}", 3, f"{k}_{key}_w")
                a["pub"].append("w")
                changed = True
        if changed:
            con.execute("UPDATE news_kv SET value=? WHERE key=?", (json.dumps(d), k))
        elif all("w" in a["pub"] for a in d.values()):
            pass
