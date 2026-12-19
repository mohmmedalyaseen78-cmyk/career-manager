"""The user's club academy: young prospects stored in gen_players with club_id = ACAD (-2)."""
import random

from . import talents as T
from . import db

ACAD = -2


def ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS academy(player_id INTEGER PRIMARY KEY, joined INTEGER NOT NULL)")


def _rep(con, club_id):
    r = con.execute("SELECT reputation FROM world.clubs WHERE id=?", (club_id,)).fetchone()
    return r[0] if r else 60


def target_size(rep):
    return max(5, min(18, int(round(5 + (rep - 55) * 0.33))))


def refill(con, new_season=None):
    """Release players older than 20 and top the academy up (more prospects for bigger clubs)."""
    ensure(con)
    info = con.execute("SELECT season,seed,club_id FROM career_info").fetchone()
    season, user = info["season"], info["club_id"]
    rng = random.Random(f"{info['seed']}:{season}:academy")
    ids = [r[0] for r in con.execute("SELECT player_id FROM academy")]
    rep = _rep(con, user)
    with con:
        for pid in ids:
            r = con.execute("SELECT birth_date,potential FROM v_player WHERE id=?", (pid,)).fetchone()
            age = season - int(r[0][:4]) if r else 99
            # prospects without a big future leave as they age, which keeps the academy young
            leave = (not r or age > 20 or (age >= 19 and r[1] < 76 and rng.random() < 0.6) or (age == 18 and r[1] < 68 and rng.random() < 0.3))
            if leave:
                con.execute("DELETE FROM academy WHERE player_id=?", (pid,))
                con.execute("UPDATE gen_players SET club_id=-1 WHERE id=?", (pid,))
        have = con.execute("SELECT COUNT(*) FROM academy").fetchone()[0]
        used = {r[0] for r in con.execute("SELECT name FROM v_player")}
        nid = max(10_000_000, (con.execute("SELECT MAX(id) FROM gen_players").fetchone()[0] or 0) + 1)
        country = con.execute("SELECT l.country FROM world.clubs c JOIN world.leagues l ON l.id=c.league_id WHERE c.id=?", (user,)).fetchone()[0]
        q = 0.8 + (rep - 55) / 60.0
        for _ in range(max(0, target_size(rep) - have)):
            y = T.generate_youth(rng, used, season, ACAD, country, academy_quality=max(0.5, q), next_id=nid)
            nid += 1
            # academy cards are weak; only the potential can be huge
            y["ovr"] = min(y["ovr"], 56 if y["potential"] < 80 else 52)
            y["potential"] = max(y["potential"], y["ovr"] + 1)
            if rng.random() < 0.25:                       # a few older prospects (18-20)
                age = rng.randint(18, 20)
                y["birth_date"] = f"{season - age}{y['birth_date'][4:]}"
            y["wage"], y["contract_end"] = 0, season + 5
            cols = list(y)
            con.execute(f"INSERT INTO gen_players({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [y[c] for c in cols])
            con.execute("INSERT INTO academy(player_id,joined) VALUES(?,?)", (y["id"], season))


def members(con):
    ensure(con)
    return db.squad(con, ACAD)


def promote(con, pid):
    from . import play as P
    ensure(con)
    info = con.execute("SELECT season,club_id,cur_date FROM career_info").fetchone()
    if not con.execute("SELECT 1 FROM academy WHERE player_id=?", (pid,)).fetchone():
        raise ValueError("ليس من لاعبي الأكاديمية")
    if not P.window(info["cur_date"])[0]:
        raise ValueError("الترقية للفريق الأول ممكنة فقط خلال فترات الانتقالات")
    p = con.execute("SELECT birth_date,potential,ovr FROM v_player WHERE id=?", (pid,)).fetchone()
    age = info["season"] - int(p["birth_date"][:4])
    if age <= 17:
        raise ValueError("يجب أن يتجاوز عمر اللاعب 17 سنة ليُرقّى")
    val = T.market_value(p["ovr"], p["potential"], age)
    with con:
        con.execute("DELETE FROM academy WHERE player_id=?", (pid,))
        P.set_state(con, pid, club_id=info["club_id"], wage=T.weekly_wage(val), value=val, contract_end=info["season"] + 3)
