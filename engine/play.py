"""Playable layer: user preferences (formation/XI/tactics), live match handling, offseason (development, contracts, youth)."""
import json
import random

from . import attrs as A
from . import db, jobs as J, manager as M, negotiation as N, season as S
from . import talents as T
from .match import FORMATIONS, MatchSession, auto_lineup, available
from .names_ar import pick_unique_name  # noqa: F401

DEFAULT_PREFS = dict(formation="4-3-3", mentality="balanced", pressing=50, tempo=50, line="normal", xi=[], bench=[], roles={}, bench_locked=False, captain=None, pk=None, fk_far=None, fk_near=None, ck_r=None, ck_l=None)


ROLES = {  # position -> [(key, Arabic label)] ; first is the default
    "LB": [("balanced", "ظهير متوازن"), ("attacking", "ظهير هجومي"), ("defensive", "ظهير دفاعي")],
    "RB": [("balanced", "ظهير متوازن"), ("attacking", "ظهير هجومي"), ("defensive", "ظهير دفاعي")],
    "CB": [("balanced", "قلب دفاع متوازن"), ("stopper", "مدافع قاطع"), ("ballplaying", "مدافع بنّاء")],
    "CDM": [("balanced", "ارتكاز متوازن"), ("holding", "ارتكاز ثابت"), ("playmaker", "ارتكاز صانع")],
    "CM": [("balanced", "وسط متوازن"), ("box", "وسط شامل"), ("playmaker", "وسط صانع"), ("holding", "وسط دفاعي")],
    "CAM": [("balanced", "صانع ألعاب"), ("shadow", "مهاجم ثانٍ"), ("creator", "مبدع")],
    "LM": [("balanced", "جناح وسط متوازن"), ("wide", "جناح عريض"), ("inside", "جناح داخلي")],
    "RM": [("balanced", "جناح وسط متوازن"), ("wide", "جناح عريض"), ("inside", "جناح داخلي")],
    "LW": [("balanced", "جناح متوازن"), ("wide", "جناح عريض"), ("inside", "جناح يقطع للداخل")],
    "RW": [("balanced", "جناح متوازن"), ("wide", "جناح عريض"), ("inside", "جناح يقطع للداخل")],
    "ST": [("balanced", "رأس حربة متوازن"), ("target", "رأس حربة مرتكز"), ("poacher", "قناص"), ("false9", "مهاجم وهمي")],
    "GK": [("balanced", "حارس متوازن"), ("sweeper", "حارس مندفع")],
}
ROLE_MODS = {  # temporary in-match attribute shifts
    "attacking": dict(crossing=4, sprint_speed=2, stamina=2, standing_tackle=-4, def_awareness=-4, interceptions=-3),
    "defensive": dict(standing_tackle=3, def_awareness=4, interceptions=3, crossing=-4, dribbling=-3),
    "stopper": dict(standing_tackle=4, aggression=3, heading_accuracy=2, short_passing=-3, vision=-3),
    "ballplaying": dict(short_passing=4, long_passing=4, vision=3, ball_control=2, standing_tackle=-3, aggression=-3),
    "holding": dict(interceptions=4, def_awareness=4, standing_tackle=3, finishing=-4, shot_power=-3, dribbling=-3),
    "playmaker": dict(vision=5, short_passing=4, long_passing=4, standing_tackle=-4, interceptions=-3),
    "box": dict(stamina=5, standing_tackle=2, finishing=2, vision=-2),
    "shadow": dict(positioning=4, finishing=4, composure=2, long_passing=-4),
    "creator": dict(vision=5, short_passing=3, dribbling=3, finishing=-3),
    "wide": dict(crossing=5, sprint_speed=3, finishing=-3, short_passing=-2),
    "inside": dict(finishing=4, dribbling=3, long_shots=3, crossing=-5),
    "target": dict(strength=5, heading_accuracy=5, jumping=3, sprint_speed=-3, dribbling=-3),
    "poacher": dict(finishing=5, positioning=5, composure=2, short_passing=-4, stamina=-3),
    "false9": dict(vision=5, short_passing=4, dribbling=3, finishing=-3, heading_accuracy=-4),
    "sweeper": dict(gk_kicking=4, gk_speed=4, gk_positioning=-2),
}
PLAN_GROUPS = {
    "pace": ("السرعة", ["acceleration", "sprint_speed"]),
    "shooting": ("التسديد", ["finishing", "shot_power", "long_shots", "volleys"]),
    "passing": ("التمرير", ["short_passing", "long_passing", "vision", "crossing"]),
    "dribbling": ("المراوغة", ["dribbling", "ball_control", "agility", "balance"]),
    "defending": ("الدفاع", ["interceptions", "def_awareness", "standing_tackle", "sliding_tackle"]),
    "physical": ("البدنية", ["stamina", "strength", "jumping", "aggression"]),
    "goalkeeping": ("حراسة المرمى", ["gk_diving", "gk_handling", "gk_reflexes", "gk_positioning"]),
}


def get_plans(con):
    return get_setting(con, "plans", {}) or {}


def set_plan(con, pid, group):
    pl = get_plans(con)
    if group in (None, "", "none"):
        pl.pop(str(pid), None)
    elif group in PLAN_GROUPS:
        pl[str(pid)] = group
    else:
        raise ValueError("bad plan")
    put_setting(con, "plans", pl)
    return pl


def _apply_role(p, role):
    mods = ROLE_MODS.get(role)
    if not mods or not p.get("attrs"):
        return p
    names = A.ATTRS
    at = list(A.unpack(p["attrs"]))
    for k, d in mods.items():
        i = names.index(k)
        at[i] = max(1, min(99, at[i] + d))
    q = dict(p)
    q["attrs"] = A.pack(at)
    return q


def get_prefs(con):
    s = json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}")
    p = dict(DEFAULT_PREFS)
    p.update(s.get("prefs", {}))
    return p


def set_prefs(con, **kw):
    s = json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}")
    p = s.get("prefs", {})
    for k, v in kw.items():
        if k == "formation" and v not in FORMATIONS:
            raise ValueError("bad formation")
        if k == "mentality" and v not in ("defensive", "balanced", "attacking"):
            raise ValueError("bad mentality")
        if k == "line" and v not in ("low", "normal", "high"):
            raise ValueError("bad line")
        if k in ("pressing", "tempo"):
            v = max(0, min(100, int(v)))
        if k == "roles":
            v = {k: r for k, r in (v or {}).items() if k.split(":")[0] in ROLES and r in {x[0] for x in ROLES[k.split(":")[0]]}}
        if k == "captain" or k in TAKER_KEYS:
            v = int(v) if v not in (None, "", 0, "0") else None
        if k in DEFAULT_PREFS:
            p[k] = v
    s["prefs"] = p
    with con:
        con.execute("UPDATE career_info SET settings=?", (json.dumps(s, ensure_ascii=False),))
    return get_prefs(con)


def get_setting(con, key, default=None):
    return json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}").get(key, default)


def put_setting(con, key, value):
    s = json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}")
    s[key] = value
    with con:
        con.execute("UPDATE career_info SET settings=?", (json.dumps(s, ensure_ascii=False),))


def slot_keys(slots):
    """Per-slot role keys: 'LB:0', 'CB:0', 'CB:1', 'CM:0', 'CM:1' ... so each slot can get its own role."""
    seen, out = {}, []
    for s in slots:
        out.append(f"{s}:{seen.get(s, 0)}")
        seen[s] = seen.get(s, 0) + 1
    return out


PRESET_KEYS = ("bench_locked", "formation", "mentality", "pressing", "tempo", "line", "xi", "bench", "roles", "captain", "pk", "fk_far", "fk_near", "ck_r", "ck_l")
TAKER_KEYS = ("pk", "fk_far", "fk_near", "ck_r", "ck_l")


def get_presets(con):
    pr = get_setting(con, "presets", None)
    if pr is None:
        pr = [dict(id=1, name="الأساسية 4-3-3", default=True, data=dict(formation="4-3-3", mentality="balanced", pressing=50, tempo=50, line="normal", xi=[], bench=[], roles={})),
              dict(id=2, name="هجومية 4-2-4", default=False, data=dict(formation="4-2-4", mentality="attacking", pressing=65, tempo=62, line="high", xi=[], bench=[], roles={})),
              dict(id=3, name="دفاعية 4-1-4-1", default=False, data=dict(formation="4-1-4-1", mentality="defensive", pressing=40, tempo=44, line="low", xi=[], bench=[], roles={}))]
        put_setting(con, "presets", pr)
    return pr


def save_preset(con, name, pid=None):
    """Store the CURRENT tactics (formation, mentality, line, pressing, tempo, XI, bench, per-slot roles) as a named preset."""
    name = (name or "").strip()[:30]
    if not name:
        raise ValueError("اكتب اسماً للخطة")
    cur = get_prefs(con)
    pr = get_presets(con)
    snap = {k: cur.get(k) for k in PRESET_KEYS}
    for p in pr:
        if (pid and p["id"] == pid) or (not pid and p["name"] == name):
            p.update(name=name, data=snap)
            put_setting(con, "presets", pr)
            return pr
    if len(pr) >= 12:
        raise ValueError("الحد الأقصى 12 خطة محفوظة")
    nid = max([p["id"] for p in pr] + [0]) + 1
    pr.append(dict(id=nid, name=name, data=snap, default=False))
    put_setting(con, "presets", pr)
    return pr


def apply_preset(con, pid):
    pr = get_presets(con)
    p = next((x for x in pr if x["id"] == pid), None)
    if not p:
        raise ValueError("الخطة غير موجودة")
    set_prefs(con, **{k: v for k, v in p["data"].items() if v is not None})
    return get_prefs(con)


def delete_preset(con, pid):
    pr = [x for x in get_presets(con) if x["id"] != pid]
    put_setting(con, "presets", pr)
    return pr


def default_preset(con, pid):
    pr = get_presets(con)
    for x in pr:
        x["default"] = x["id"] == pid
    put_setting(con, "presets", pr)
    return pr


def _roles(res, prefs):
    roles = prefs.get("roles") or {}
    keys = slot_keys([sp for sp, _ in res])
    out = []
    for k, (sp, p) in zip(keys, res):
        r = roles.get(k) or roles.get(sp)
        out.append((sp, _apply_role(p, r)) if r else (sp, p))
    return out


def user_side(squad, prefs):
    """(lineup, bench) honouring the manager's chosen XI when valid, else auto. Missing/unavailable picks are replaced."""
    f = prefs.get("formation", "4-3-3")
    auto, bench = auto_lineup(squad, f)
    xi = [i for i in prefs.get("xi", [])]
    by = {p["id"]: p for p in squad}
    slots0 = FORMATIONS[f]
    if len(xi) == 11 and len(set(xi)) == 11 and all(i in by and available(by[i]) for i in xi):
        res = [(slots0[k], by[xi[k]]) for k in range(11)]   # exact manager placement, slot by slot
        used = set(xi)
        pref = [by[i] for i in prefs.get("bench", []) if i in by and i not in used and available(by[i])]
        rest = sorted([p for p in squad if available(p) and p["id"] not in used and p["id"] not in {q["id"] for q in pref}], key=lambda p: -p["ovr"])
        return _roles(res, prefs), (pref if prefs.get("bench_locked") else (pref + rest)[:9])
    chosen = [by[i] for i in xi if i in by and available(by[i])]
    if len(chosen) < 11:
        # fill the rest with best auto players not chosen
        for _, p in auto:
            if len(chosen) < 11 and p["id"] not in {c["id"] for c in chosen}:
                chosen.append(p)
    chosen = chosen[:11]
    slots = FORMATIONS[f]
    left, res = list(chosen), [None] * 11
    for i in sorted(range(11), key=lambda k: slots[k] != "GK"):
        sp = slots[i]
        pool = [p for p in left if (sp == "GK") == (p["pos"] == "GK")] or left
        best = max(pool, key=lambda p: A.ovr_in_slot(p["attrs"], p["pos"], p["pos2"].split(","), sp))
        res[i] = (sp, best)
        left.remove(best)
    res = _roles(res, prefs)
    used = {p["id"] for _, p in res}
    bn = sorted([p for p in squad if available(p) and p["id"] not in used], key=lambda p: -p["ovr"])[:9]
    return res, bn


def auto_captain(squad):
    """Highest-rated player (older wins ties)."""
    return max(squad, key=lambda p: (p["ovr"], -int(p["birth_date"][:4])))["id"] if squad else None


def side_extras(squad, prefs):
    ids = {p["id"] for p in squad}
    cap = prefs.get("captain") if prefs.get("captain") in ids else auto_captain(squad)
    return dict(captain=cap, takers={k: prefs.get(k) for k in TAKER_KEYS if prefs.get(k) in ids})


def tactics_of(prefs):
    return dict(mentality=prefs["mentality"], pressing=prefs["pressing"], tempo=prefs["tempo"], line=prefs.get("line", "normal"))


def next_user_fixture(con):
    info = con.execute("SELECT club_id FROM career_info").fetchone()
    return con.execute("SELECT * FROM fixtures WHERE played=0 AND (home_id=? OR away_id=?) ORDER BY date,id LIMIT 1",
                       (info["club_id"], info["club_id"])).fetchone()


def start_live(con):
    """Create a MatchSession for the user's next fixture (the next date must be the fixture's date)."""
    info = con.execute("SELECT * FROM career_info").fetchone()
    fx = next_user_fixture(con)
    if fx is None:
        return None
    prefs = get_prefs(con)
    user = info["club_id"]
    hs, as_ = db.squad(con, fx["home_id"]), db.squad(con, fx["away_id"])
    if fx["home_id"] == user:
        hl, hb = user_side(hs, prefs)
        al, ab = auto_lineup(as_)
    else:
        hl, hb = auto_lineup(hs)
        al, ab = user_side(as_, prefs)
    seed = ((info["seed"] * 1000003 + int(fx["date"].replace("-", ""))) + fx["id"]) & 0x7FFFFFFF
    H = dict(club_id=fx["home_id"], lineup=hl, bench=hb, tactics=tactics_of(prefs) if fx["home_id"] == user else None,
             **side_extras(hs, prefs if fx["home_id"] == user else {}))
    A_ = dict(club_id=fx["away_id"], lineup=al, bench=ab, tactics=tactics_of(prefs) if fx["away_id"] == user else None,
              **side_extras(as_, prefs if fx["away_id"] == user else {}))
    side = 0 if fx["home_id"] == user else 1
    from .derbies import derby_name
    dn = derby_name(con, fx["home_id"], fx["away_id"])
    from . import comps as _c
    ko = _c.ko_info(con, fx)
    cfg = dict(variance=1.35) if dn else {}
    if ko:
        cfg["ko"] = ko
    ms = MatchSession(H, A_, seed, settings=cfg or None, auto=(side != 0, side != 1))
    return ms, dict(fixture=dict(fx), side=side, derby=dn, ko=ko)


def finish_day(con, fixture_id, res):
    """Commit the user's (live-played) result and simulate the rest of that date."""
    return S.advance_matchday(con, user_result=(fixture_id, res))


def squad_view(con, club_id, season):
    out = []
    for p in db.squad(con, club_id):
        at = list(p["attrs"]) if not isinstance(p["attrs"], (bytes, bytearray)) else list(A.unpack(p["attrs"]))
        out.append(dict(p, attrs=at))
    return out


# ---------------------------------------------------------------- offseason
def pot_cap(r):
    return r["potential"]


def purge_injuries(con, season):
    con.execute("CREATE TABLE IF NOT EXISTS inj_log(season INTEGER, player_id INTEGER, date TEXT, days INTEGER, cause TEXT)")
    con.execute("DELETE FROM inj_log WHERE season<?", (season,))


def offseason(con, on_rows):
    """Develop every player, renew AI contracts, release the user's expired contracts, refill thin squads with new talents."""
    info = con.execute("SELECT season,seed,club_id FROM career_info").fetchone()
    new_season, user = info["season"], info["club_id"]  # called AFTER end_season (season already incremented)
    rng = random.Random(f"{info['seed']}:{new_season}:offseason")
    stats = {r[0]: r for r in on_rows}
    plans = get_plans(con)
    matches = 38.0
    rows = con.execute("SELECT id,pos,birth_date,ovr,potential,growth,attrs,club_id,contract_end,wage,injury_days,morale "
                       "FROM v_player WHERE club_id IS NOT NULL AND (club_id>0 OR club_id=-2)").fetchall()
    upd = []
    retired = 0
    for r in rows:
        age = new_season - int(r["birth_date"][:4]) - 1  # age during the season that just ended
        if r["club_id"] != user and age >= 30:
            pr = {30: .05, 31: .14, 32: .30, 33: .50, 34: .72}.get(age, 1.0 if age >= 38 else .93)
            if r["ovr"] >= 80 and age < 38:
                pr *= 0.5
            if rng.random() < pr:                      # AI clubs release / retire their old players
                upd.append((r["id"], -1, r["ovr"], r["potential"], r["attrs"], 0, 0, new_season, 70, 100, 70, 0, 0))
                retired += 1
                continue
        st = stats.get(r["id"])
        share = min(1.0, (st[3] / 90.0) / matches) if st else 0.0
        avg = (st[6] / st[7]) if st and st[7] else 0.0
        cq = 0.6
        if r["club_id"] == user:
            tr = get_training(con)
            cq += {"low": -0.08, "normal": 0.0, "high": 0.10}[tr["intensity"]] + (0.10 if tr["focus"] == "youth" and age <= 21 else 0)
        ovr = T.season_development(r["ovr"], r["potential"], age, r["growth"] or 1, share, avg, min(0.95, cq), r["morale"], r["injury_days"], 0.8, rng)
        pot = max(ovr, T.update_potential(r["ovr"], r["potential"], age, share, rng))
        if r["club_id"] == user or r["club_id"] == -2:
            ovr = r["ovr"]                       # the user's squad develops week by week (devplan), not once a year
            pot = max(ovr, pot)
        d = ovr - r["ovr"]
        at = r["attrs"]
        plan = None
        if plan and age <= 31 and ovr < pot_cap(r):
            ovr += 1
            d += 1
        if (d or plan) and at:
            a = list(A.unpack(at))
            a = [max(1, min(99, x + d)) for x in a]
            if plan:
                for k in PLAN_GROUPS[plan][1]:
                    i = A.ATTRS.index(k)
                    a[i] = min(99, a[i] + (4 if age <= 21 else 3 if age <= 26 else 2))
            at = A.pack(a)
        ce = r["contract_end"] or new_season
        wage, club = r["wage"], r["club_id"]
        if ce < new_season:  # contract expired
            if club == user:
                club = 0  # leaves as a free agent
            else:
                ce = new_season + rng.randint(1, 4)
        val = T.market_value(ovr, pot, age + 1)
        upd.append((r["id"], club, ovr, pot, at, wage, val, ce, 70, 100, 70, 0, 0))
    with con:
        con.executemany("INSERT INTO player_state(player_id,club_id,ovr,potential,attrs,wage,value,contract_end,form,fitness,morale,injury_days,status) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(player_id) DO UPDATE SET club_id=excluded.club_id,ovr=excluded.ovr,"
                        "potential=excluded.potential,attrs=excluded.attrs,wage=excluded.wage,value=excluded.value,contract_end=excluded.contract_end,"
                        "form=70,fitness=100,morale=excluded.morale,injury_days=0,status=0", upd)
    # refill: every club to at least 22 players (new talents), unique names
    used = {r[0] for r in con.execute("SELECT name FROM v_player")}
    nid = max(10_000_000, (con.execute("SELECT MAX(id) FROM gen_players").fetchone()[0] or 0) + 1)
    country = {r[0]: r[1] for r in con.execute("SELECT c.id,l.country FROM world.clubs c JOIN world.leagues l ON l.id=c.league_id")}
    cnt = {r[0]: r[1] for r in con.execute("SELECT club_id,COUNT(*) FROM v_player WHERE club_id IS NOT NULL GROUP BY club_id")}
    new = 0
    lvl = {}
    for cid, in [(c,) for c in country]:
        top = [r[0] for r in con.execute("SELECT ovr FROM v_player WHERE club_id=? ORDER BY ovr DESC LIMIT 14", (cid,))]
        lvl[cid] = sum(top) / len(top) if top else 62
    with con:
        for cid, ctry in country.items():
            for _ in range(max(0, 23 - cnt.get(cid, 0))):
                if cid == user:
                    y = T.generate_youth(rng, used, new_season, cid, ctry, next_id=nid)
                else:
                    roll = rng.random()
                    if roll < 0.55:
                        y = T.generate_youth(rng, used, new_season, cid, ctry, next_id=nid)
                    elif roll < 0.97:
                        y = T.generate_player(rng, used, new_season, cid, ctry, lvl[cid], "established")
                    elif roll < 0.995:
                        y = T.generate_player(rng, used, new_season, cid, ctry, lvl[cid], "talent")
                    else:
                        y = T.generate_player(rng, used, new_season, cid, ctry, lvl[cid], "star")
                    y["id"] = nid
                nid += 1
                cols = list(y)
                con.execute(f"INSERT INTO gen_players({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [y[c] for c in cols])
                new += 1
    loans = return_loans(con)
    sc = SCOUT_COST[get_scouting(con)]
    if sc:
        f = N.get_finance(con, user)
        N._set_finance(con, user, max(0, f["transfer_budget"] - sc))
    return dict(developed=len(upd), retired=retired, new_talents=new, loans_returned=loans)


def end_of_season(con):
    """Run end_season then the offseason. Returns summary."""
    from . import comps
    comps.record_honours_and_qualifiers(con)
    from . import news
    news.season_end(con)
    seen = []
    ns = S.end_season(con, on_season_stats=lambda rows: seen.extend([tuple(r) for r in rows]))
    rep = offseason(con, seen)
    from . import db as _db
    _db.reset_season_cache()
    _db._SEASON['s'] = con.execute('SELECT season FROM career_info').fetchone()[0]
    from . import academy
    academy.refill(con)
    purge_injuries(con, con.execute("SELECT season FROM career_info").fetchone()[0])
    comps.ensure_season(con)
    J.season_reputation_update(con)
    from . import devplan
    devplan.process(con)
    return dict(new_season=ns, **rep)


# ---------------------------------------------------------------- condition (user's club only)
def set_state(con, pid, **cols):
    r = con.execute("SELECT 1 FROM player_state WHERE player_id=?", (pid,)).fetchone()
    if not r:
        p = con.execute("SELECT club_id,ovr,potential,attrs,wage,value,contract_end,form,fitness,morale,injury_days,status "
                        "FROM v_player WHERE id=?", (pid,)).fetchone()
        con.execute("INSERT INTO player_state(player_id,club_id,ovr,potential,attrs,wage,value,contract_end,form,fitness,morale,"
                    "injury_days,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (pid, *tuple(p)))
    sets = ",".join(f"{k}=?" for k in cols)
    con.execute(f"UPDATE player_state SET {sets} WHERE player_id=?", (*cols.values(), pid))


def post_day(con, summary):
    """After a matchday: fatigue/recovery, injuries, suspensions, form and morale for the USER's club; pay installments."""
    info = con.execute("SELECT club_id,season,seed,cur_date FROM career_info").fetchone()
    user = info["club_id"]
    rng = random.Random(f"{info['seed']}:{info['cur_date']}:cond")
    played = {}
    ev_inj, ev_red = {}, set()
    won = lost = False
    u = summary.get("user") if summary else None
    if u:
        fid = u["fixture_id"]
        for r in con.execute("SELECT player_id,club_id,minutes,rating,rc FROM match_player_stats WHERE fixture_id=?", (fid,)):
            if r["club_id"] == user:
                played[r["player_id"]] = r
                if r["rc"]:
                    ev_red.add(r["player_id"])
        for r in con.execute("SELECT player_id,club_id FROM match_events WHERE fixture_id=? AND type='injury'", (fid,)):
            if r["club_id"] == user:
                ev_inj[r["player_id"]] = rng.choice([7, 10, 14, 14, 21, 28, 35, 49, 63])
        hg, ag = u["score"]
        mine, theirs = (hg, ag) if u["home"] == user else (ag, hg)
        won, lost = mine > theirs, mine < theirs
    sq = db.squad(con, user)
    top = {p["id"] for p in sorted(sq, key=lambda p: -p["ovr"])[:14]}
    swing = 0
    if u:
        from .derbies import derby_name
        fxr = con.execute("SELECT home_id,away_id FROM fixtures WHERE id=?", (u["fixture_id"],)).fetchone()
        if fxr and derby_name(con, fxr[0], fxr[1]):
            swing = 3 if won else -3 if lost else 0
    con.execute("CREATE TABLE IF NOT EXISTS inj_log(season INTEGER, player_id INTEGER, date TEXT, days INTEGER, cause TEXT)")
    with con:
        for p in sq:
            pid = p["id"]
            inj = max(0, p["injury_days"] - 7)
            fit, form, mor, stat = p["fitness"], p["form"], p["morale"], p["status"]
            if pid in played:
                pl = played[pid]
                fit = max(45, fit - int(pl["minutes"] / 90 * 14))
                if pl["rating"]:
                    form = int(max(25, min(95, 0.6 * form + 0.4 * (50 + (pl["rating"] - 6.0) * 25))))
            else:
                fit = min(100, fit + 10)
            if won:
                mor = min(95, mor + 3 if pid in played else mor + 1)
            elif lost:
                mor = max(25, mor - 3 if pid in played else mor - 1)
            mor = max(20, min(95, mor + swing))
            if u and pid not in played and pid in top and inj == 0 and p["status"] == 0:
                mor = max(20, mor - 2)            # a good player left out feels it
            tr = get_training(con)
            if pid not in played:
                fit = min(100, fit + {"fitness": 6, "balanced": 2}.get(tr["focus"], 2) - {"low": -3, "normal": 0, "high": 4}[tr["intensity"]])
            if inj == 0 and rng.random() < {"low": 0.003, "normal": 0.007, "high": 0.016}[tr["intensity"]]:
                inj = rng.choice([4, 7, 10, 14, 21])
            if pid in ev_inj:
                inj = ev_inj[pid]
            if inj > 0 and inj != max(0, p["injury_days"] - 7) and (p["injury_days"] == 0 or pid in ev_inj):
                con.execute("INSERT INTO inj_log(season,player_id,date,days,cause) VALUES(?,?,?,?,?)",
                            (info["season"], pid, info["cur_date"], inj, "match" if pid in ev_inj else "training"))
            if stat == 1 and pid not in ev_red:
                stat = 0
            if pid in ev_red:
                stat = 1
            fit = min(100, fit + 5) if pid not in played else fit
            if (inj, fit, form, mor, stat) != (p["injury_days"], p["fitness"], p["form"], p["morale"], p["status"]):
                set_state(con, pid, injury_days=inj, fitness=fit, form=form, morale=mor, status=stat)
    N.settle_due_payments(con)
    from . import devplan
    devplan.process(con)


# ---------------------------------------------------------------- transfer window, incoming offers, training, scouting
SCOUT_COST = [0, 1_000_000, 2_500_000, 5_000_000]   # per season, taken from the transfer budget at rollover
TRAIN_FOCUS = ("balanced", "attack", "defense", "fitness", "youth")
TRAIN_INT = ("low", "normal", "high")


def window(cur_date):
    """(open, days_left): summer 1 Jun - 31 Aug, winter 1 - 31 Jan."""
    from datetime import date
    d = date.fromisoformat(cur_date)
    for (m1, d1, m2, d2) in ((6, 1, 8, 31), (1, 1, 1, 31)):
        a, b = date(d.year, m1, d1), date(d.year, m2, d2)
        if a <= d <= b:
            return True, (b - d).days
    return False, 0


def get_training(con):
    t = get_setting(con, "training", {}) or {}
    return dict(focus=t.get("focus", "balanced"), intensity=t.get("intensity", "normal"))


def set_training(con, focus=None, intensity=None):
    t = get_training(con)
    if focus:
        if focus not in TRAIN_FOCUS:
            raise ValueError("bad focus")
        t["focus"] = focus
    if intensity:
        if intensity not in TRAIN_INT:
            raise ValueError("bad intensity")
        t["intensity"] = intensity
    put_setting(con, "training", t)
    return t


def get_scouting(con):
    return int(get_setting(con, "scouting", 0) or 0)


def set_scouting(con, level):
    level = int(level)
    if not 0 <= level <= 3:
        raise ValueError("scouting level 0..3")
    put_setting(con, "scouting", level)
    return level


def generate_incoming(con, salt=''):
    """After a matchday: with some probability an AI club bids for one of the user's players (only while the window is open)."""
    info = con.execute("SELECT club_id,cur_date,seed,season FROM career_info").fetchone()
    open_, left = window(info["cur_date"])
    if not open_:
        return None
    N.ensure_schema(con)
    active = [r for r in con.execute("SELECT state FROM negotiation WHERE status='active'")]
    sells = [s for s in (N.from_json(r[0]) for r in active) if s["kind"] == "sell"]
    if len(sells) >= 4:
        return None
    rng = random.Random(f"{info['seed']}:{info['cur_date']}:incoming{salt}")
    user = info["club_id"]
    from . import listing as L
    listed = {int(k): v for k, v in L.get(con).items() if v["kind"] == "sale"}
    sq = sorted(db.squad(con, user), key=lambda p: -p["ovr"])
    already = {s["ctx"]["player"]["id"] for s in sells}
    lpool = [p for p in sq if p["id"] in listed and p["id"] not in already and p["injury_days"] == 0]
    if lpool and rng.random() < 0.85:
        p = rng.choice(lpool)                      # a listed player attracts interest much more often
        ask = None                                  # clubs name their own price
    else:
        if rng.random() > 0.15:
            return None
        pool = [p for p in sq[:20] if p["id"] not in already and p["injury_days"] == 0 and p["id"] not in {q["id"] for q in lpool}]
        if not pool:
            return None
        p = rng.choice(pool)
        ask = None
    age = info["season"] - int(p["birth_date"][:4])
    strength = L._club_strength(con)
    rows = [r for r in con.execute("SELECT id,reputation FROM world.clubs WHERE id<>?", (user,))]
    fit = [r for r in rows if p["ovr"] - 9 <= strength.get(r["id"], 0) <= p["ovr"] + 3]     # a club that would actually use him
    cands = fit or rows
    rng.shuffle(cands)
    diff = get_setting(con, "difficulty", "realistic")
    for c in cands[:60]:
        fin = N.get_finance(con, c["id"])
        if fin["transfer_budget"] < p["value"] * (0.5 if p["id"] in listed else 0.8):
            continue
        ctx = N.build_context(con, "sell", p["id"], c["id"], difficulty=diff, window_open=open_, window_days_left=left,
                              interest=rng.random())
        st = N.new_negotiation(ctx)
        if st["current_offer"] > fin["transfer_budget"]:
            continue
        if ask and st["current_offer"] < ask * 0.8:
            continue                                   # the user set an asking price: ignore lowball bids
        st["created"] = info["cur_date"]
        N.save(con, st)
        return st["id"]
    return None


def expire_incoming(con, days=14):
    from datetime import date
    info = con.execute("SELECT cur_date FROM career_info").fetchone()
    cur = date.fromisoformat(info["cur_date"])
    N.ensure_schema(con)
    for r in con.execute("SELECT id,state FROM negotiation WHERE status='active'").fetchall():
        st = N.from_json(r["state"])
        if st["kind"] == "sell" and st.get("created") and (cur - date.fromisoformat(st["created"])).days > days:
            st["status"] = "failed"
            st["fail_reason"] = "walked_away"
            N.save(con, st)
        if not window(info["cur_date"])[0] and st["kind"] in ("buy", "loan", "sell") and st["status"] == "active":
            st["status"] = "failed"
            st["fail_reason"] = "window_closed"
            N.save(con, st)


def return_loans(con):
    """At rollover loanees go back to their parent club."""
    N.ensure_schema(con)
    n = 0
    with con:
        for r in con.execute("SELECT player_id,terms FROM deal_terms").fetchall():
            t = json.loads(r["terms"])
            if t.get("loan_from"):
                set_state(con, r["player_id"], club_id=t["loan_from"])
                t["loan_from"] = None
                con.execute("UPDATE deal_terms SET terms=? WHERE player_id=?", (json.dumps(t), r["player_id"]))
                n += 1
    return n


# ---------------------------------------------------------------- season goals and rewards
def _season_numbers(con):
    info = con.execute("SELECT club_id,season FROM career_info").fetchone()
    user, season = info["club_id"], info["season"]
    lid = J.league_of(con, user) if hasattr(J, "league_of") else None
    tb = S.table(con, season, lid) if lid else []
    row = next((r for r in tb if r["club_id"] == user), None)
    pos = (tb.index(row) + 1) if row else None
    reps = {r[0]: r[1] for r in con.execute("SELECT id,reputation FROM world.clubs")}
    ids = [r["club_id"] for r in tb]
    exp = 1 + sum(1 for c in ids if reps.get(c, 0) > reps.get(user, 0))
    cs = con.execute("""SELECT COUNT(*) FROM fixtures f JOIN results r ON r.fixture_id=f.id WHERE f.season=? AND f.league_id=? AND
        ((f.home_id=? AND r.ag=0) OR (f.away_id=? AND r.hg=0))""", (season, lid, user, user)).fetchone()[0] if lid else 0
    cup = con.execute("SELECT COALESCE(MAX(round),0) FROM fixtures WHERE season=? AND league_id BETWEEN 1000 AND 1999 AND (home_id=? OR away_id=?)",
                      (season, user, user)).fetchone()[0]
    cuprounds = con.execute("SELECT MAX(rounds) FROM comp_info WHERE season=? AND comp='cup' AND league_id BETWEEN 1000 AND 1999 AND league_id IN "
                            "(SELECT DISTINCT league_id FROM fixtures WHERE season=? AND (home_id=? OR away_id=?))", (season, season, user, user)).fetchone()[0] or 5
    # blend reputation rank with current squad strength rank so the objectives follow the club's real condition
    def strength(c):
        top = sorted((p["ovr"] for p in db.squad(con, c)), reverse=True)[:14]
        return sum(top) / len(top) if top else 0
    st = {c: strength(c) for c in ids}
    srank = 1 + sum(1 for c in ids if st[c] > st.get(user, 0))
    exp = round((exp + srank) / 2)
    return dict(pos=pos, expected=exp, gf=row["gf"] if row else 0, clean=cs, cup=cup, cuprounds=cuprounds, size=len(tb), played=row["p"] if row else 0,
                w=row["w"] if row else 0, l=row["l"] if row else 0, pts=row["pts"] if row else 0)


def goal_targets(n):
    """Season objectives scaled to the club: ambitious for the big sides, modest for the small ones."""
    size = max(4, n["size"])
    games = 2 * (size - 1)
    frac = (n["expected"] - 1) / max(1, size - 1)                 # 0 = favourite ... 1 = bottom
    atk = round(games * (1.85 - 0.85 * frac))
    clean = round(games * (0.40 - 0.22 * frac))
    cup = max(2, min(n["cuprounds"], round(n["cuprounds"] - 1 - 2.5 * frac)))
    cup_label = "بلوغ النهائي" if cup >= n["cuprounds"] else "بلوغ نصف نهائي الكأس المحلية" if cup == n["cuprounds"] - 1 else "بلوغ ربع نهائي الكأس المحلية" if cup == n["cuprounds"] - 2 else f"بلوغ الدور {cup} من الكأس المحلية"
    if frac < 0.25:
        extra = ("wins", f"تحقيق {round(games * 0.66)} فوزاً في الدوري", round(games * 0.66))
    elif frac < 0.7:
        extra = ("pts", f"جمع {round(games * 1.45)} نقطة في الدوري", round(games * 1.45))
    else:
        extra = ("pts", f"جمع {round(games * 1.05)} نقطة للبقاء بأمان", round(games * 1.05))
    return atk, clean, cup, cup_label, extra


GOAL_REWARD = dict(pos=(3_000_000, 1), atk=(2_000_000, 1), **{"def": (2_000_000, 1)}, cup=(2_500_000, 1), extra=(2_000_000, 1))


def season_goals(con):
    n = _season_numbers(con)
    atk, clean, cup, cup_label, extra = goal_targets(n)
    exp = n["expected"]
    rows = [("pos", f"إنهاء الدوري في المركز {exp} أو أفضل", n["pos"] or 99, exp),
            ("atk", f"تسجيل {atk} هدفاً في الدوري أو أكثر", n["gf"], atk),
            ("def", f"الحفاظ على نظافة الشباك في {clean} مباراة", n["clean"], clean),
            ("cup", cup_label, n["cup"], cup),
            ("extra", extra[1], n["w"] if extra[0] == "wins" else n["pts"], extra[2])]
    out = []
    for k, label, cur, tgt in rows:
        done = cur <= tgt if k == "pos" else cur >= tgt
        money, rep = GOAL_REWARD[k]
        out.append(dict(key=k, label=label, current=cur, target=tgt, done=bool(done), money=money, rep=rep, lower_is_better=(k == "pos")))
    return out


def apply_rewards(con, goals, champion=False, cup_won=False, euro_won=False):
    user = con.execute("SELECT club_id FROM career_info").fetchone()[0]
    money = rep = 0
    items = []
    for g in goals:
        if g["done"]:
            money += g["money"]; rep += g["rep"]
            items.append(dict(label=g["label"], money=g["money"], rep=g["rep"]))
    for ok, label, m, r in ((champion, "لقب الدوري", 10_000_000, 4), (cup_won, "لقب الكأس المحلية", 5_000_000, 2), (euro_won, "لقب بطولة أوروبية", 8_000_000, 4)):
        if ok:
            money += m; rep += r
            items.append(dict(label=label, money=m, rep=r))
    from . import jobs as J
    bc = J.board_confidence(con)
    if bc["value"] >= 78:
        money += 4_000_000; items.append(dict(label="رضا الإدارة: دعم إضافي لميزانية الانتقالات", money=4_000_000, rep=0))
    elif bc["value"] < 30:
        money -= 4_000_000; items.append(dict(label="استياء الإدارة: خُفّضت ميزانية الانتقالات", money=-4_000_000, rep=0))
    if money:
        f = N.get_finance(con, user)
        N._set_finance(con, user, max(0, f["transfer_budget"] + money))
    if rep:
        M.add_reputation(con, rep)
    ach = get_setting(con, "achievements", []) or []
    return dict(items=items, money=money, rep=rep)
