"""Domestic cups (both tiers of a country, single-leg knockout) and two European knockout competitions for qualified clubs only.
Fixtures live in the same `fixtures` table with comp != 'league'. Next rounds are drawn when the previous round is complete."""
import json
import random
from datetime import date, timedelta

from .fixtures import round_date

CUP_BASE = 1000      # league_id of a country's cup = 1000 + index (countries sorted)
EURO = {"CL": 2000, "EL": 2001}
EURO_NAME = {"CL": "دوري أبطال أوروبا", "EL": "الدوري الأوروبي"}
CUP_NAME_AR = {"England": "كأس إنجلترا", "Spain": "كأس إسبانيا", "Germany": "كأس ألمانيا", "Italy": "كأس إيطاليا", "France": "كأس فرنسا"}
CL_QUOTA = {"England": 4, "Spain": 3, "Germany": 3, "Italy": 3, "France": 3}
EL_QUOTA = dict(CL_QUOTA)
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
        return d["CL"], d["EL"]
    cl, el = [], []
    for ctry in _countries(con):
        t1 = [r[0] for r in con.execute(
            "SELECT c.id FROM world.clubs c JOIN world.leagues l ON l.id=c.league_id JOIN club_season cs ON cs.club_id=c.id AND cs.season=? "
            "WHERE l.country=? AND l.tier=1 AND cs.league_id=l.id ORDER BY c.reputation DESC", (season, ctry))]
        q1, q2 = CL_QUOTA[ctry], EL_QUOTA[ctry]
        cl += t1[:q1]
        el += t1[q1:q1 + q2]
    return cl, el


def _has_kv(con):
    con.execute("CREATE TABLE IF NOT EXISTS comp_kv(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return True


def ensure_season(con):
    """Idempotently create this season's cup/European round-1 fixtures and metadata."""
    ensure_schema(con)
    _has_kv(con)
    season, seed = con.execute("SELECT season,seed FROM career_info").fetchone()
    if con.execute("SELECT 1 FROM comp_info WHERE season=?", (season,)).fetchone():
        return False
    rng = random.Random(f"{seed}:{season}:comps")
    with con:
        for idx, ctry in enumerate(_countries(con)):
            clubs = [r[0] for r in con.execute(
                "SELECT cs.club_id FROM club_season cs JOIN world.leagues l ON l.id=cs.league_id JOIN world.clubs c ON c.id=cs.club_id "
                "WHERE cs.season=? AND l.country=? ORDER BY c.reputation DESC, c.id", (season, ctry))]
            if len(clubs) < 4:
                continue
            _make_knockout(con, season, "cup", CUP_BASE + idx, CUP_NAME_AR.get(ctry, "كأس " + ctry), clubs, rng, 4, 5, 3, seeded_byes=True)
        cl, el = _qualifiers(con, season)
        for key, ids, first, off in (("CL", cl, 6, 4), ("EL", el, 7, 5)):
            if len(ids) >= 8:
                _make_groups(con, season, key, ids, rng, first, off)
            elif len(ids) >= 4:
                _make_knockout(con, season, "euro", EURO[key], EURO_NAME[key], ids, rng, first + 2, 8, off, seeded_byes=False)
    return True


GROUP_BASE = 2100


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
    rounds = size.bit_length() - 1
    last = json.loads(gci["dates"])[-1]
    base = date.fromisoformat(last)
    dates = [(base + timedelta(days=21 + 21 * i)).isoformat() for i in range(rounds)]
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


def winner_of(con, f):
    """Winner club id of a played knockout fixture row (draws are decided by the stored shoot-out)."""
    r = con.execute("SELECT hg,ag FROM results WHERE fixture_id=?", (f["id"],)).fetchone()
    if r is None:
        return None
    if r["hg"] != r["ag"]:
        return f["home_id"] if r["hg"] > r["ag"] else f["away_id"]
    w = con.execute("SELECT winner_id FROM comp_result WHERE fixture_id=?", (f["id"],)).fetchone()
    return w[0] if w else f["home_id"]


def resolve_draw(con, f, hg, ag, rng):
    """Called when a knockout match ends level: extra time is folded into the score; a shoot-out decides it."""
    if f["comp"] in ("league", "euro_g") or hg != ag:
        return None
    w = f["home_id"] if rng.random() < 0.5 else f["away_id"]
    con.execute("INSERT OR REPLACE INTO comp_result VALUES(?,?,1)", (f["id"], w))
    return w


def advance(con):
    """Draw the next round of every knockout whose current round is complete. Returns number of fixtures created."""
    ensure_schema(con)
    _has_kv(con)
    season, seed = con.execute("SELECT season,seed FROM career_info").fetchone()
    made = 0
    for ci in con.execute("SELECT * FROM comp_info WHERE season=?", (season,)).fetchall():
        lid = ci["league_id"]
        if ci["comp"] == "euro_g":
            if not con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND played=0", (season, lid)).fetchone():
                made += _start_knockout_from_groups(con, season, seed, ci)
            continue
        cur = con.execute("SELECT MAX(round) FROM fixtures WHERE season=? AND league_id=?", (season, lid)).fetchone()[0]
        if cur is None or cur >= ci["rounds"]:
            continue
        if con.execute("SELECT 1 FROM fixtures WHERE season=? AND league_id=? AND round=? AND played=0", (season, lid, cur)).fetchone():
            continue
        win = [winner_of(con, f) for f in con.execute("SELECT * FROM fixtures WHERE season=? AND league_id=? AND round=? ORDER BY id", (season, lid, cur))]
        if cur == 1:
            b = con.execute("SELECT value FROM comp_kv WHERE key=?", (f"byes_{season}_{lid}",)).fetchone()
            win = (json.loads(b[0]) if b else []) + win
        rng = random.Random(f"{seed}:{season}:{lid}:{cur}")
        rng.shuffle(win)
        dates = json.loads(ci["dates"])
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
        remaining = 2 ** (ci["rounds"] - rnd)
        row = []
        for f in fx:
            w = winner_of(con, f) if f["played"] else None
            pens = con.execute("SELECT pens FROM comp_result WHERE fixture_id=?", (f["id"],)).fetchone()
            row.append(dict(home=f["home_id"], away=f["away_id"], hg=f["hg"], ag=f["ag"], winner=w, pens=bool(pens and pens[0]), date=f["date"]))
        out.append(dict(round=rnd, label=_round_label(remaining), fixtures=row, date=json.loads(ci["dates"])[rnd - 1]))
    return dict(name=ci["name"], comp=ci["comp"], rounds=out)


def user_status(con, club_id, season):
    """(comp_name, result_text, won) for every competition of this season the club took part in."""
    out = []
    for ci in con.execute("SELECT * FROM comp_info WHERE season=?", (season,)).fetchall():
        lid = ci["league_id"]
        fx = con.execute("SELECT * FROM fixtures WHERE season=? AND league_id=? AND (home_id=? OR away_id=?) ORDER BY round", (season, lid, club_id, club_id)).fetchall()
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
        remaining = 2 ** (ci["rounds"] - max(reached, 1)) if reached else 2 ** (ci["rounds"] - 1)
        if won:
            txt = "بطل"
        elif reached:
            txt = "خرج في " + _round_label(2 ** (ci["rounds"] - reached)) if last and last[1] != club_id else "وصل إلى " + _round_label(2 ** (ci["rounds"] - reached))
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
    cl, el = [], []
    for ctry in _countries(con):
        t1 = con.execute("SELECT id FROM world.leagues WHERE country=? AND tier=1", (ctry,)).fetchone()[0]
        order = [r["club_id"] for r in S.table(con, season, t1)]
        q1, q2 = CL_QUOTA[ctry], EL_QUOTA[ctry]
        cl += order[:q1]
        el += order[q1:q1 + q2]
    with con:
        con.execute("INSERT OR REPLACE INTO comp_kv VALUES(?,?)", (f"euro_{season + 1}", json.dumps({"CL": cl, "EL": el})))
