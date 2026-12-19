"""Domestic cups (both tiers of a country, single-leg knockout) and two European knockout competitions for qualified clubs only.
Fixtures live in the same `fixtures` table with comp != 'league'. Next rounds are drawn when the previous round is complete."""
import json
import random
from datetime import date, timedelta

from .fixtures import round_date

CUP_BASE = 1000      # league_id of a country's cup = 1000 + index (countries sorted)
EURO = {"CL": 2000, "EL": 2001, "ECL": 2002}
EURO_NAME = {"CL": "دوري أبطال أوروبا", "EL": "الدوري الأوروبي", "ECL": "دوري المؤتمر الأوروبي"}
CUP_NAME_AR = {"England": "كأس إنجلترا", "Spain": "كأس إسبانيا", "Germany": "كأس ألمانيا", "Italy": "كأس إيطاليا", "France": "كأس فرنسا"}
CL_QUOTA = {"England": 8, "Spain": 7, "Germany": 7, "Italy": 7, "France": 7}      # 36 clubs in the league phase
EL_QUOTA = {"England": 4, "Spain": 4, "Germany": 4, "Italy": 4, "France": 4}      # 20 clubs
ECL_QUOTA = {"England": 4, "Spain": 4, "Germany": 4, "Italy": 4, "France": 4}     # 20 clubs
_ST_CL = [("الملحق", 8), ("دور الـ16", 8), ("ربع النهائي", 4), ("نصف النهائي", 2), ("النهائي", 1)]
_ST_EL = [("الملحق", 4), ("ربع النهائي", 4), ("نصف النهائي", 2), ("النهائي", 1)]
# key -> league-phase id, clubs going straight to the knockout, play-off places (rank range), stage names, first round, offset
CFG = {"CL": dict(lid=2100, direct=8, po=(8, 24), stages=_ST_CL, first=6, off=4),
       "EL": dict(lid=2101, direct=4, po=(4, 12), stages=_ST_EL, first=7, off=5),
       "ECL": dict(lid=2102, direct=4, po=(4, 12), stages=_ST_EL, first=8, off=6)}
KEY_OF_LP = {v["lid"]: k for k, v in CFG.items()}
ROUND_NAME = {1: "النهائي", 2: "نصف النهائي", 4: "ربع النهائي", 8: "دور الـ16", 16: "دور الـ32", 32: "دور الـ64"}

SQL = """
CREATE TABLE IF NOT EXISTS comp_result(fixture_id INTEGER PRIMARY KEY, winner_id INTEGER NOT NULL, pens INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS comp_info(season INTEGER NOT NULL, comp TEXT NOT NULL, league_id INTEGER NOT NULL, name TEXT NOT NULL,
  rounds INTEGER NOT NULL, dates TEXT NOT NULL, PRIMARY KEY(season, league_id));
CREATE TABLE IF NOT EXISTS club_honours(season INTEGER NOT NULL, comp_name TEXT NOT NULL, result TEXT NOT NULL, won INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(season, comp_name));
"""


def ensure_schema(con):
    con.executescript(SQL)


def _countries(con):
    return sorted({r[0] for r in con.execute("SELECT DISTINCT country FROM world.leagues")})


def _round_label(n_remaining_matches):
    return ROUND_NAME.get(n_remaining_matches, f"الدور {n_remaining_matches * 2}")


def _dates(season, rounds, first_league_round, gap, offset_days):
    return [(date.fromisoformat(round_date(season, first_league_round + i * gap)) + timedelta(days=offset_days)).isoformat() for i in range(rounds)]


def _qualifiers(con, season):
    """European places: from the previous season's final tables (stored at rollover); the first season uses club reputation."""
    stored = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"euro_{season}",)).fetchone() if _has_kv(con) else None
    if stored:
        d = json.loads(stored[0])
        return d["CL"], d["EL"], d.get("ECL", [])
    cl, el, ecl = [], [], []
    for ctry in _countries(con):
        t1 = [r[0] for r in con.execute(
            "SELECT c.id FROM world.clubs c JOIN world.leagues l ON l.id=c.league_id JOIN club_season cs ON cs.club_id=c.id AND cs.season=? "
            "WHERE l.country=? AND l.tier=1 AND cs.league_id=l.id ORDER BY c.reputation DESC", (season, ctry))]
        q1, q2, q3 = CL_QUOTA[ctry], EL_QUOTA[ctry], ECL_QUOTA[ctry]
        cl += t1[:q1]
        el += t1[q1:q1 + q2]
        ecl += t1[q1 + q2:q1 + q2 + q3]
    return cl, el, ecl


def _has_kv(con):
    con.execute("CREATE TABLE IF NOT EXISTS comp_kv(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return True


def ensure_season(con):
    """Idempotently create this season's cup/European round-1 fixtures and metadata."""
    ensure_schema(con)
    _has_kv(con)
    season, seed = con.execute("SELECT season,seed FROM career_info").fetchone()
    if con.execute("SELECT 1 FROM comp_info WHERE season=?", (season,)).fetchone():
        return _migrate_legacy_euro(con, season, seed)
    rng = random.Random(f"{seed}:{season}:comps")
    with con:
        for idx, ctry in enumerate(_countries(con)):
            clubs = [r[0] for r in con.execute(
                "SELECT cs.club_id FROM club_season cs JOIN world.leagues l ON l.id=cs.league_id JOIN world.clubs c ON c.id=cs.club_id "
                "WHERE cs.season=? AND l.country=? ORDER BY c.reputation DESC, c.id", (season, ctry))]
            if len(clubs) < 4:
                continue
            _make_knockout(con, season, "cup", CUP_BASE + idx, CUP_NAME_AR.get(ctry, "كأس " + ctry), clubs, rng, 4, 5, 3, seeded_byes=True)
        cl, el, ecl = _qualifiers(con, season)
        for key, ids in (("CL", cl), ("EL", el), ("ECL", ecl)):
            if len(ids) >= 12:
                _make_league_phase(con, season, key, ids, rng)
    return True


GROUP_BASE = 2100
LP_ROUNDS_GAP = 2


def _lp_draw(pots, country, rng):
    """Draw the 8 opponents of every club (2 per pot, one at home and one away), avoiding same-country games when possible."""
    n = len(pots[0])

    def edges_of(pots, par):
        e = []
        for a in range(4):
            k = par[a][0]
            for i in range(n):
                e.append((pots[a][i], pots[a][(i + k) % n]))
            for b in range(a + 1, 4):
                sh, th = par[(a, b)]
                for i in range(n):
                    e.append((pots[a][i], pots[b][(i + sh) % n]))
                    e.append((pots[b][(i + th) % n], pots[a][i]))
        return e

    def rand_par():
        par = {a: (rng.randint(1, n // 2),) for a in range(4)}
        for a in range(4):
            for b in range(a + 1, 4):
                sh = rng.randrange(n)
                par[(a, b)] = (sh, rng.choice([x for x in range(n) if x != sh]))
        return par

    def clash(e):
        return sum(1 for h, a in e if country.get(h) == country.get(a))

    pots = [list(p) for p in pots]
    par = rand_par()
    best = clash(edges_of(pots, par))
    for _ in range(6000):
        if best == 0:
            break
        pp, pr = [list(p) for p in pots], dict(par)
        if rng.random() < 0.7:
            a = rng.randrange(4)
            i, j = rng.sample(range(n), 2)
            pp[a][i], pp[a][j] = pp[a][j], pp[a][i]
        else:
            pr = rand_par() if rng.random() < 0.2 else pr
            if pr is par:
                pr = rand_par()
        c = clash(edges_of(pp, pr))
        if c <= best:
            best, pots, par = c, pp, pr
    return edges_of(pots, par)


def _edge_colour(edges, rng, tries=40):
    """Split the games into matchdays so that nobody plays twice on one matchday (Kempe-chain edge colouring)."""
    teams = sorted({x for e in edges for x in e})
    deg = max(sum(1 for e in edges if t in e) for t in teams)
    for ncol in (deg, deg + 1, deg + 2):
        for _ in range(tries if ncol == deg else 400):
            order = list(range(len(edges)))
            rng.shuffle(order)
            at = {t: {} for t in teams}
            col = {}
            ok = True
            for ei in order:
                u, v = edges[ei]
                fu = [c for c in range(ncol) if c not in at[u]]
                fv = [c for c in range(ncol) if c not in at[v]]
                common = [c for c in fu if c in fv]
                if common:
                    c = rng.choice(common)
                else:
                    if not fu or not fv:
                        ok = False
                        break
                    a, b = fu[0], fv[0]
                    chain, x, c = [], v, a
                    while c in at[x]:
                        y = at[x][c]
                        chain.append((x, y, c))
                        x, c = y, (b if c == a else a)
                        if x == u:
                            break
                    if x == u:
                        ok = False
                        break
                    for x, y, c in chain:
                        del at[x][c], at[y][c]
                    for x, y, c in chain:
                        nc = b if c == a else a
                        at[x][nc] = y
                        at[y][nc] = x
                        col[(min(x, y), max(x, y), "k")] = nc
                    c = a
                at[u][c] = v
                at[v][c] = u
            if not ok:
                continue
            res = {}
            for t in teams:
                for c, o in at[t].items():
                    res[(t, o)] = c
            out = []
            for (h, a) in edges:
                out.append(res[(h, a)])
            return out, ncol
    raise RuntimeError("could not schedule the league phase")


def _make_league_phase(con, season, key, ids, rng):
    """New-format Champions League: one table of 36, 8 games each (4 home, 4 away) against opponents drawn from 4 pots."""
    rep = {r[0]: (r[1], r[2]) for r in con.execute("SELECT c.id,c.reputation,l.country FROM world.clubs c JOIN world.leagues l ON l.id=c.league_id")}
    ids = sorted(ids, key=lambda c: -rep[c][0])
    n = len(ids) // 4
    pots = [ids[i * n:(i + 1) * n] for i in range(4)]
    ids = [c for p in pots for c in p]
    country = {c: rep[c][1] for c in ids}
    if n % 1 or n < 3:
        raise RuntimeError("league phase needs at least 12 clubs")
    edges = _lp_draw(pots, country, rng)
    cols, ncol = _edge_colour(edges, rng)
    cfg = CFG[key]
    lid = cfg["lid"]
    dates = _dates(season, ncol, cfg["first"], LP_ROUNDS_GAP, cfg["off"])
    con.execute("INSERT INTO comp_info VALUES(?,?,?,?,?,?)", (season, "euro_l", lid, EURO_NAME[key] + " — مرحلة الدوري", ncol, json.dumps(dates)))
    con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"lp_{season}_{lid}", json.dumps(ids)))
    con.executemany("INSERT INTO fixtures(season,league_id,comp,round,date,home_id,away_id) VALUES(?,?,?,?,?,?,?)",
                    [(season, lid, "euro_l", c + 1, dates[c], h, a) for (h, a), c in zip(edges, cols)])


def lp_table(con, season, lid):
    k = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"lp_{season}_{lid}",)).fetchone()
    if not k:
        return []
    t = {c: dict(club_id=c, p=0, w=0, d=0, l=0, gf=0, ga=0, pts=0) for c in json.loads(k[0])}
    for h, a, hg, ag in con.execute("SELECT f.home_id,f.away_id,r.hg,r.ag FROM fixtures f JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=?", (season, lid)):
        for c, gf, ga in ((h, hg, ag), (a, ag, hg)):
            x = t[c]
            x["p"] += 1; x["gf"] += gf; x["ga"] += ga
            if gf > ga:
                x["w"] += 1; x["pts"] += 3
            elif gf == ga:
                x["d"] += 1; x["pts"] += 1
            else:
                x["l"] += 1
    return sorted(t.values(), key=lambda x: (-x["pts"], -(x["gf"] - x["ga"]), -x["gf"], x["club_id"]))


def _start_playoff(con, season, seed, lci):
    """After the league phase: 1-8 go straight to the round of 16, 9-24 play the play-off (two legs), 25+ are out."""
    lid = lci["league_id"]
    key = KEY_OF_LP[lid]
    cfg = CFG[key]
    kl = EURO[key]
    if con.execute("SELECT 1 FROM comp_info WHERE season=? AND league_id=?", (season, kl)).fetchone():
        return 0
    tb = [x["club_id"] for x in lp_table(con, season, lid)]
    direct, po = tb[:cfg["direct"]], tb[cfg["direct"]:cfg["po"][1]]
    clubs = []
    for i in range(len(po) // 2):                                  # 9v24, 10v23 ...; the seeded side hosts the second leg
        clubs += [po[len(po) - 1 - i], po[i]]
    rng = random.Random(f"{seed}:{season}:po")
    stages = len(cfg["stages"])
    rounds = 2 * (stages - 1) + 1
    d = date.fromisoformat(json.loads(lci["dates"])[-1]) + timedelta(days=21)
    dates = []
    for _ in range(stages - 1):
        dates += [d.isoformat(), (d + timedelta(days=7)).isoformat()]
        d += timedelta(days=21)
    dates.append((d + timedelta(days=7)).isoformat())
    with con:
        con.execute("INSERT INTO comp_info VALUES(?,?,?,?,?,?)", (season, "euro", kl, EURO_NAME[key], rounds, json.dumps(dates)))
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"direct_{season}_{kl}", json.dumps(dict(direct=direct, rank={c: i + 1 for i, c in enumerate(tb)}))))
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"stages_{season}_{kl}", json.dumps(cfg["stages"])))
        _insert_round(con, season, "euro", kl, 1, dates[0], clubs, [], rng)
    return len(po) // 2



def _rr(teams):
    """Double round-robin schedule (circle method): list of rounds, each a list of (home, away)."""
    t = list(teams)
    if len(t) % 2:
        t.append(None)
    n = len(t)
    first = []
    for r in range(n - 1):
        pairs = [(t[i], t[n - 1 - i]) for i in range(n // 2) if t[i] is not None and t[n - 1 - i] is not None]
        first.append([(a, b) if (r + i) % 2 == 0 else (b, a) for i, (a, b) in enumerate(pairs)])
        t = [t[0]] + [t[-1]] + t[1:-1]
    return first + [[(b, a) for a, b in rd] for rd in first]


def _make_groups(con, season, key, ids, rng, first_round, offset):
    """Group stage: seeded pots (by position in the qualification list), 4-team groups, home & away, top two go through."""
    ng = max(2, len(ids) // 4)
    pots = [ids[i:i + ng] for i in range(0, len(ids), ng)]
    groups = [[] for _ in range(ng)]
    for pot in pots:
        pot = list(pot)
        rng.shuffle(pot)
        for i, c in enumerate(pot):
            groups[i % ng].append(c)
    lid = GROUP_BASE + (0 if key == "CL" else 1)
    scheds = [_rr(g) for g in groups]
    rounds = max(len(sc) for sc in scheds)
    dates = _dates(season, rounds, first_round, 3, offset)
    con.execute("INSERT INTO comp_info VALUES(?,?,?,?,?,?)", (season, "euro_g", lid, EURO_NAME[key] + " — دور المجموعات", rounds, json.dumps(dates)))
    con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"groups_{season}_{lid}", json.dumps(groups)))
    rows = [(season, lid, "euro_g", r + 1, dates[r], h, a) for sc in scheds for r, rd in enumerate(sc) for h, a in rd]
    con.executemany("INSERT INTO fixtures(season,league_id,comp,round,date,home_id,away_id) VALUES(?,?,?,?,?,?,?)", rows)


def group_tables(con, season, lid):
    """[[ {club_id,p,w,d,l,gf,ga,pts} sorted ]] per group."""
    g = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"groups_{season}_{lid}",)).fetchone()
    if not g:
        return []
    out = []
    for grp in json.loads(g[0]):
        t = {c: dict(club_id=c, p=0, w=0, d=0, l=0, gf=0, ga=0, pts=0) for c in grp}
        for f in con.execute("SELECT f.home_id,f.away_id,r.hg,r.ag FROM fixtures f JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=?", (season, lid)):
            h, a, hg, ag = f
            if h not in t or a not in t:
                continue
            for c, gf, ga in ((h, hg, ag), (a, ag, hg)):
                x = t[c]
                x["p"] += 1; x["gf"] += gf; x["ga"] += ga
                if gf > ga:
                    x["w"] += 1; x["pts"] += 3
                elif gf == ga:
                    x["d"] += 1; x["pts"] += 1
                else:
                    x["l"] += 1
        out.append(sorted(t.values(), key=lambda x: (-x["pts"], -(x["gf"] - x["ga"]), -x["gf"], x["club_id"])))
    return out


def _start_knockout_from_groups(con, season, seed, gci):
    key = "CL" if gci["league_id"] == GROUP_BASE else "EL"
    kl = EURO[key]
    if con.execute("SELECT 1 FROM comp_info WHERE season=? AND league_id=?", (season, kl)).fetchone():
        return 0
    tabs = group_tables(con, season, gci["league_id"])
    win = [t[0]["club_id"] for t in tabs]
    run = [t[1]["club_id"] for t in tabs]
    rng = random.Random(f"{seed}:{season}:{kl}:ko")
    rng.shuffle(run)
    for i, w in enumerate(win):                       # a winner never meets his own group's runner-up
        if run[i] == [t[1]["club_id"] for t in tabs][i]:
            j = (i + 1) % len(run)
            run[i], run[j] = run[j], run[i]
    clubs = [c for pair in zip(win, run) for c in pair]
    size = 1
    while size < len(clubs):
        size *= 2
    stages = size.bit_length() - 1
    rounds = 2 * (stages - 1) + 1                     # every stage but the final is two-legged
    base = date.fromisoformat(json.loads(gci["dates"])[-1])
    d = base + timedelta(days=21)
    dates = []
    for _ in range(stages - 1):
        dates += [d.isoformat(), (d + timedelta(days=7)).isoformat()]
        d += timedelta(days=28)
    dates.append(d.isoformat())
    with con:
        con.execute("INSERT INTO comp_info VALUES(?,?,?,?,?,?)", (season, "euro", kl, EURO_NAME[key], rounds, json.dumps(dates)))
        _insert_round(con, season, "euro", kl, 1, dates[0], clubs, [], rng)
    return len(clubs) // 2


def _make_knockout(con, season, comp, league_id, name, clubs, rng, first_round, gap, offset, seeded_byes):
    n = len(clubs)
    size = 1
    while size < n:
        size *= 2
    rounds = size.bit_length() - 1
    dates = _dates(season, rounds, first_round, gap, offset)
    con.execute("INSERT INTO comp_info VALUES(?,?,?,?,?,?)", (season, comp, league_id, name, rounds, json.dumps(dates)))
    byes = size - n
    bye_clubs = clubs[:byes] if seeded_byes else []
    rest = [c for c in clubs if c not in bye_clubs]
    rng.shuffle(rest)
    _insert_round(con, season, comp, league_id, 1, dates[0], rest, bye_clubs, rng)


def _insert_round(con, season, comp, league_id, rnd, d, clubs, byes, rng):
    """Pair `clubs` (those with byes are recorded as already through)."""
    rows = [(season, league_id, comp, rnd, d, clubs[i], clubs[i + 1]) for i in range(0, len(clubs) - 1, 2)]
    con.executemany("INSERT INTO fixtures(season,league_id,comp,round,date,home_id,away_id) VALUES(?,?,?,?,?,?,?)", rows)
    if byes:
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"byes_{season}_{league_id}", json.dumps(byes)))


def leg_of(comp, rounds, rnd):
    """0 = single match, 1/2 = first/second leg (European knockouts only; the final is a single match)."""
    if comp != "euro" or rnd == rounds:
        return 0
    return 1 if rnd % 2 else 2


def stage_info(con, ci, rnd):
    """(label, ties) of the stage a round belongs to."""
    k = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"stages_{ci['season']}_{ci['league_id']}",)).fetchone() if ci["comp"] == "euro" else None
    if k:
        st = json.loads(k[0])
        i = len(st) - 1 if rnd == ci["rounds"] else (rnd + 1) // 2 - 1
        return st[i][0], st[i][1]
    t = stage_ties(ci["comp"], ci["rounds"], rnd)
    return _round_label(t), t


def stage_ties(comp, rounds, rnd):
    """How many ties are played in the stage this round belongs to."""
    if comp != "euro":
        return 2 ** (rounds - rnd)
    stages = (rounds + 1) // 2
    return 1 if rnd == rounds else 2 ** (stages - (rnd + 1) // 2)


def ko_info(con, f):
    """None when the match can end level (league, groups, first legs); otherwise what decides it:
    {leg, prev=(goals already scored by this fixture's home side, by its away side) in the first leg}."""
    if f["comp"] in ("league", "euro_g", "euro_l"):
        return None
    ci = con.execute("SELECT comp,rounds FROM comp_info WHERE season=? AND league_id=?", (f["season"], f["league_id"])).fetchone()
    if ci is None:
        return None
    leg = leg_of(ci["comp"], ci["rounds"], f["round"])
    if leg == 1:
        return None
    if leg == 2:
        r = con.execute("SELECT r.hg,r.ag FROM fixtures x JOIN results r ON r.fixture_id=x.id WHERE x.season=? AND x.league_id=? AND x.round=? AND x.home_id=? AND x.away_id=?",
                        (f["season"], f["league_id"], f["round"] - 1, f["away_id"], f["home_id"])).fetchone()
        return dict(leg=2, prev=(r["ag"], r["hg"]) if r else (0, 0))
    return dict(leg=0, prev=(0, 0))


def winner_of(con, f):
    """Winner club id of a played knockout fixture row (draws are decided by the stored shoot-out)."""
    r = con.execute("SELECT hg,ag FROM results WHERE fixture_id=?", (f["id"],)).fetchone()
    if r is None:
        return None
    ko = ko_info(con, f) if f["comp"] == "euro" else None
    if f["comp"] == "euro" and ko is None and f["comp"] != "league":
        ci = con.execute("SELECT rounds FROM comp_info WHERE season=? AND league_id=?", (f["season"], f["league_id"])).fetchone()
        if ci and leg_of("euro", ci["rounds"], f["round"]) == 1:
            return None                                   # first leg: nobody is through yet
    hg, ag = (r["hg"] + ko["prev"][0], r["ag"] + ko["prev"][1]) if ko else (r["hg"], r["ag"])
    if hg != ag:
        return f["home_id"] if hg > ag else f["away_id"]
    w = con.execute("SELECT winner_id FROM comp_result WHERE fixture_id=?", (f["id"],)).fetchone()
    return w[0] if w else f["home_id"]


def resolve_draw(con, f, hg, ag, rng, pens=None):
    """Called when a knockout match ends. If the tie (aggregate for second legs) is level a shoot-out decides it:
    `pens` = the played shoot-out (winner_side, score) when the user played it live, otherwise it is simulated."""
    ko = ko_info(con, f)
    if ko is None or hg + ko["prev"][0] != ag + ko["prev"][1]:
        return None
    if pens:
        w = f["home_id"] if pens["winner_side"] == 0 else f["away_id"]
        sc = list(pens["score"])
    else:
        w = f["home_id"] if rng.random() < 0.5 else f["away_id"]
        hi = rng.choice([4, 5, 5, 6, 7])
        lo = max(2, hi - rng.choice([1, 1, 2]))
        sc = [hi, lo] if w == f["home_id"] else [lo, hi]
    con.execute("INSERT OR REPLACE INTO comp_result VALUES(?,?,1)", (f["id"], w))
    _has_kv(con)
    con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"pens_{f['id']}", json.dumps(sc)))
    return w


def advance(con):
    """Draw the next round of every knockout whose current round is complete. Returns number of fixtures created."""
    ensure_schema(con)
    _has_kv(con)
    season, seed = con.execute("SELECT season,seed FROM career_info").fetchone()
    made = 0
    for ci in con.execute("SELECT * FROM comp_info WHERE season=?", (season,)).fetchall():
        lid = ci["league_id"]
        if ci["comp"] == "euro_l":
            if not con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND played=0", (season, lid)).fetchone():
                made += _start_playoff(con, season, seed, ci)
            continue
        if ci["comp"] == "euro_g":
            if not con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND played=0", (season, lid)).fetchone():
                made += _start_knockout_from_groups(con, season, seed, ci)
            continue
        cur = con.execute("SELECT MAX(round) FROM fixtures WHERE season=? AND league_id=?", (season, lid)).fetchone()[0]
        if cur is None or cur >= ci["rounds"]:
            continue
        if con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND round=? AND played=0", (season, lid, cur)).fetchone():
            continue
        dates = json.loads(ci["dates"])
        cur_fx = con.execute("SELECT * FROM fixtures WHERE season=? AND league_id=? AND round=? ORDER BY id", (season, lid, cur)).fetchall()
        if leg_of(ci["comp"], ci["rounds"], cur) == 1:                # second leg: same ties, venues swapped
            with con:
                con.executemany("INSERT INTO fixtures(season,league_id,comp,round,date,home_id,away_id) VALUES(?,?,?,?,?,?,?)",
                                [(season, lid, ci["comp"], cur + 1, dates[cur], f["away_id"], f["home_id"]) for f in cur_fx])
            made += len(cur_fx)
            continue
        win = [winner_of(con, f) for f in cur_fx]
        dk = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"direct_{season}_{lid}",)).fetchone() if cur == 2 else None
        if dk:                                                         # round of 16: seeds 1-8 meet the play-off winners (best seed gets the lowest-ranked winner)
            info = json.loads(dk[0])
            rk = info["rank"]
            win.sort(key=lambda c: -rk[str(c)])
            clubs = [x for w, d_ in zip(win, info["direct"]) for x in (w, d_)]
            with con:
                _insert_round(con, season, ci["comp"], lid, cur + 1, dates[cur], clubs, [], random.Random(seed))
            made += len(clubs) // 2
            continue
        if cur == 1:
            b = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"byes_{season}_{lid}",)).fetchone()
            win = (json.loads(b[0]) if b else []) + win
        rng = random.Random(f"{seed}:{season}:{lid}:{cur}")
        rng.shuffle(win)
        with con:
            _insert_round(con, season, ci["comp"], lid, cur + 1, dates[cur], win, [], rng)
        made += len(win) // 2
    return made


def view(con, league_id):
    """Rounds of a competition with results (for the UI)."""
    season = con.execute("SELECT season FROM career_info").fetchone()[0]
    ci = con.execute("SELECT * FROM comp_info WHERE season=? AND league_id=?", (season, league_id)).fetchone()
    if not ci:
        return None
    if ci["comp"] == "euro_l":
        out = []
        for rnd in range(1, ci["rounds"] + 1):
            fx = con.execute("SELECT f.*,r.hg,r.ag FROM fixtures f LEFT JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=? AND f.round=? ORDER BY f.id",
                             (season, league_id, rnd)).fetchall()
            out.append(dict(round=rnd, label=f"الجولة {rnd}", date=json.loads(ci["dates"])[rnd - 1],
                            fixtures=[dict(home=f["home_id"], away=f["away_id"], hg=f["hg"], ag=f["ag"], winner=None, pens=None, date=f["date"]) for f in fx]))
        return dict(name=ci["name"], comp="euro_l", rounds=out, table=lp_table(con, season, league_id))
    if ci["comp"] == "euro_g":
        out = []
        for rnd in range(1, ci["rounds"] + 1):
            fx = con.execute("SELECT f.*,r.hg,r.ag FROM fixtures f LEFT JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=? AND f.round=? ORDER BY f.id",
                             (season, league_id, rnd)).fetchall()
            out.append(dict(round=rnd, label=f"الجولة {rnd}", date=json.loads(ci["dates"])[rnd - 1],
                            fixtures=[dict(home=f["home_id"], away=f["away_id"], hg=f["hg"], ag=f["ag"], winner=None, pens=False, date=f["date"]) for f in fx]))
        return dict(name=ci["name"], comp="euro_g", rounds=out, groups=group_tables(con, season, league_id))
    out = []
    for rnd in range(1, ci["rounds"] + 1):
        fx = con.execute("SELECT f.*,r.hg,r.ag FROM fixtures f LEFT JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=? AND f.round=? ORDER BY f.id",
                         (season, league_id, rnd)).fetchall()
        slabel, remaining = stage_info(con, ci, rnd)
        leg = leg_of(ci["comp"], ci["rounds"], rnd)
        row = []
        for f in fx:
            w = winner_of(con, f) if f["played"] else None
            pens = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"pens_{f['id']}",)).fetchone() if f["played"] else None
            d = dict(home=f["home_id"], away=f["away_id"], hg=f["hg"], ag=f["ag"], winner=w, pens=json.loads(pens[0]) if pens else None, date=f["date"])
            if leg == 2 and f["played"]:
                ko = ko_info(con, f)
                d["agg"] = [f["hg"] + ko["prev"][0], f["ag"] + ko["prev"][1]]
            row.append(d)
        out.append(dict(round=rnd, label=slabel + ("" if not leg else " — الذهاب" if leg == 1 else " — الإياب"), fixtures=row, date=json.loads(ci["dates"])[rnd - 1]))
    return dict(name=ci["name"], comp=ci["comp"], rounds=out)


def user_status(con, club_id, season):
    """(comp_name, result_text, won) for every competition of this season the club took part in."""
    out = []
    for ci in con.execute("SELECT * FROM comp_info WHERE season=?", (season,)).fetchall():
        lid = ci["league_id"]
        fx = con.execute("SELECT * FROM fixtures WHERE season=? AND league_id=? AND (home_id=? OR away_id=?) ORDER BY round", (season, lid, club_id, club_id)).fetchall()
        if ci["comp"] == "euro_l":
            tb = lp_table(con, season, lid)
            for pos, x in enumerate(tb, 1):
                if x["club_id"] == club_id:
                    done = not con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND played=0", (season, lid)).fetchone()
                    cfg = CFG[KEY_OF_LP[lid]]
                    how = "مباشرة إلى الأدوار الإقصائية" if pos <= cfg["direct"] else "إلى الملحق" if pos <= cfg["po"][1] else "خرج"
                    out.append((ci["name"], (f"{how} — المركز {pos} من {len(tb)}" if done else f"المركز {pos} من {len(tb)}"), 0))
            continue
        if ci["comp"] == "euro_g":
            for gi, tb in enumerate(group_tables(con, season, lid)):
                for pos, x in enumerate(tb, 1):
                    if x["club_id"] == club_id:
                        done = not con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND played=0", (season, lid)).fetchone()
                        out.append((ci["name"], ("تأهل " if pos <= 2 else "خرج ") + f"— المركز {pos} في المجموعة" if done else f"المركز {pos} في المجموعة", 0))
            continue
        b = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"byes_{season}_{lid}",)).fetchone()
        had_bye = bool(b and club_id in json.loads(b[0]))
        if not fx and not had_bye:
            continue
        reached, won = 0, 0
        last = None
        for f in fx:
            if f["played"]:
                w = winner_of(con, f)
                reached = f["round"]
                if w == club_id and f["round"] == ci["rounds"]:
                    won = 1
                last = (f, w)
        lab = stage_info(con, ci, reached)[0] if reached else ""
        if won:
            txt = "بطل"
        elif reached:
            txt = "خرج في " + lab if last and last[1] is not None and last[1] != club_id else "وصل إلى " + lab
        else:
            txt = "لم يلعب"
        out.append((ci["name"], txt, won))
    return out


def record_honours_and_qualifiers(con):
    """Call BEFORE season rollover: stores the user's results in each competition and next season's European places."""
    ensure_schema(con)
    _has_kv(con)
    season, club = con.execute("SELECT season,club_id FROM career_info").fetchone()
    with con:
        for name, txt, won in user_status(con, club, season):
            con.execute("INSERT OR REPLACE INTO club_honours VALUES(?,?,?,?)", (season, name, txt, won))
    # European places for next season from this season's final tables (S.table ordering)
    from . import season as S
    cl, el, ecl = [], [], []
    for ctry in _countries(con):
        t1 = con.execute("SELECT id FROM world.leagues WHERE country=? AND tier=1", (ctry,)).fetchone()[0]
        order = [r["club_id"] for r in S.table(con, season, t1)]
        q1, q2, q3 = CL_QUOTA[ctry], EL_QUOTA[ctry], ECL_QUOTA[ctry]
        cl += order[:q1]
        el += order[q1:q1 + q2]
        ecl += order[q1 + q2:q1 + q2 + q3]
    with con:
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"euro_{season + 1}", json.dumps({"CL": cl, "EL": el, "ECL": ecl})))


def draw_date(con, season, lid):
    ci = con.execute("SELECT dates FROM comp_info WHERE season=? AND league_id=?", (season, lid)).fetchone()
    return date.fromisoformat(json.loads(ci["dates"])[0]) - timedelta(days=3) if ci else None


def draw_open(con, season, lid, today=None):
    """The league-phase draw is revealed 3 days before the first match."""
    if today is None:
        today = con.execute("SELECT cur_date FROM career_info").fetchone()[0]
    d = draw_date(con, season, lid)
    return d is not None and str(today) >= d.isoformat()


def _migrate_legacy_euro(con, season, seed):
    """Saves made before the new European format: if no group-stage match has been played yet, rebuild the three league phases."""
    if not con.execute("SELECT 1 FROM comp_info WHERE season=? AND comp='euro_g'", (season,)).fetchone():
        return False
    if con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id BETWEEN 2000 AND 2199 AND played=1", (season,)).fetchone():
        return False
    rng = random.Random(f"{seed}:{season}:comps:migrate")
    with con:
        con.execute("DELETE FROM fixtures WHERE season=? AND league_id BETWEEN 2000 AND 2199", (season,))
        con.execute("DELETE FROM comp_info WHERE season=? AND league_id BETWEEN 2000 AND 2199", (season,))
        cl, el, ecl = _qualifiers(con, season)
        for key, ids in (("CL", cl), ("EL", el), ("ECL", ecl)):
            if len(ids) >= 12:
                _make_league_phase(con, season, key, ids, rng)
    return True
