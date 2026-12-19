"""Individual weekly development plans (user's squad). One game week = one tick, applied exactly once (idempotent by date).

weekly_points = BASE * age * playing_time * performance * intensity * potential * (injury)   -> clamped 0.45..1.65 (as a multiplier)
xp(attr)      = weekly_points * weight_share * group_age_tilt(attr, age)
Raising an attribute costs 18 + 0.5*(v-50) (10..43) XP; the surplus carries over. Slow natural decline per attribute group.
"""
import json
import math
import random
from datetime import date, timedelta

from . import attrs as A

BASE = 6.0
XP_SCALE = 3.4      # calibration: turns weekly points into attribute XP so a 17-year-old with 88 potential really reaches ~80 in 6 years
INTENS = {"light": ("خفيف", 0.90), "standard": ("عادي", 1.00), "intensive": ("مكثف", 1.10)}
PERIODS = (8, 12, 16, 24)
SWITCH_COOLDOWN = 14

# --- attribute groups (for age curves)
GROUP = {}
for _a in ("acceleration", "sprint_speed", "agility", "balance"):
    GROUP[_a] = "pace"
for _a in ("stamina", "strength", "jumping", "aggression"):
    GROUP[_a] = "physical"
for _a in ("vision", "positioning", "composure", "reactions", "interceptions", "def_awareness"):
    GROUP[_a] = "mental"
for _a in A.ATTRS:
    GROUP.setdefault(_a, "gk" if _a.startswith("gk_") else "technical")
GROUP_AR = dict(pace="السرعة والقدرات الانفجارية", physical="القوة والتحمل", technical="المهارات الفنية", mental="القدرات الذهنية", gk="حراسة المرمى")
_TILT = {  # (max_age, multiplier)
    "pace": [(21, 1.25), (24, 1.0), (27, .6), (30, .3), (99, .12)],
    "physical": [(21, 1.15), (26, 1.0), (30, .6), (33, .3), (99, .12)],
    "technical": [(21, 1.1), (28, 1.0), (31, .85), (34, .55), (99, .3)],
    "mental": [(21, .9), (29, 1.0), (33, .95), (36, .7), (99, .5)],
    "gk": [(20, 1.15), (24, 1.1), (30, 1.0), (33, .85), (36, .55), (99, .3)],
}
_DECLINE_START = dict(pace=28, physical=31, technical=33, mental=35, gk=34)
DECLINE_PER_YEAR = 0.25      # xp per week per year past the start age
DECLINE_COST = 55

AGE_FACTOR = [(17, 1.25), (20, 1.20), (23, 1.10), (26, 1.00), (29, 0.85), (32, 0.65), (35, 0.40), (99, 0.22)]
PT_FACTOR = [(0.10, .65), (0.30, .80), (0.60, .95), (0.85, 1.05), (9, 1.10)]
PERF_FACTOR = [(6.0, .85), (6.4, .92), (6.9, 1.00), (7.4, 1.07), (99, 1.12)]
POT_FACTOR = [(1, .60), (4, .82), (9, 1.00), (14, 1.08), (999, 1.15)]
STYLES = {  # key: (Arabic, age shift, group age bonus)
    "normal": ("نمو طبيعي", 0.0, {}),
    "early": ("نمو مبكر", 1.5, {}),
    "late": ("نمو متأخر", -1.5, {}),
    "long_peak": ("ذروة طويلة", -2.5, {}),
    "short_peak": ("ذروة قصيرة", 2.0, {}),
    "technical": ("استمرارية فنية", 0.0, {"technical": -3.0, "mental": -2.0}),
}
_STYLE_W = [("normal", 40), ("early", 15), ("late", 15), ("long_peak", 12), ("short_peak", 8), ("technical", 10)]


def _tab(tab, v, hi=False):
    for lim, f in tab:
        if v <= lim:
            return f
    return tab[-1][1]


def age_factor(age, gk=False):
    if gk:   # keepers develop later and last longer
        return _tab([(20, 1.15), (24, 1.1), (30, 1.0), (33, .85), (36, .55), (99, .3)], age)
    return _tab(AGE_FACTOR, age)


def cost(v):
    return max(10.0, min(43.0, 18 + 0.5 * (v - 50)))


# ------------------------------------------------------------------ plans
def _P(ar, en, pos, w):
    return dict(ar=ar, en=en, pos=pos, w=w)


PLANS = {
    "gk_reflex": _P("حارس ردود الفعل", "Reflex Keeper", ["GK"], dict(gk_reflexes=30, gk_diving=28, gk_positioning=24, gk_handling=18)),
    "gk_sweeper": _P("الحارس الليبرو", "Sweeper Keeper", ["GK"], dict(gk_kicking=24, short_passing=14, long_passing=14, vision=10, gk_speed=14, acceleration=6, composure=10, gk_positioning=8)),
    "gk_commanding": _P("الحارس المسيطر", "Commanding Keeper", ["GK"], dict(gk_handling=25, gk_positioning=25, jumping=14, strength=12, gk_diving=24)),
    "cb_stopper": _P("المدافع القاطع", "Stopper", ["CB"], dict(standing_tackle=20, interceptions=16, def_awareness=20, strength=14, aggression=12, heading_accuracy=18)),
    "cb_ballplaying": _P("المدافع صانع اللعب", "Ball-Playing Defender", ["CB"], dict(short_passing=20, long_passing=20, vision=14, ball_control=14, composure=14, def_awareness=18)),
    "cb_cover": _P("المدافع المغطي", "Cover Defender", ["CB"], dict(sprint_speed=16, acceleration=14, agility=10, interceptions=20, def_awareness=22, stamina=18)),
    "fb_defensive": _P("الظهير الدفاعي", "Defensive Fullback", ["LB", "RB"], dict(interceptions=20, def_awareness=20, standing_tackle=18, sliding_tackle=12, stamina=15, sprint_speed=15)),
    "fb_attacking": _P("الظهير الهجومي", "Attacking Wingback", ["LB", "RB"], dict(sprint_speed=15, acceleration=13, crossing=20, dribbling=12, ball_control=12, stamina=14, short_passing=14)),
    "fb_inverted": _P("الظهير العكسي", "Inverted Fullback", ["LB", "RB"], dict(short_passing=20, long_passing=16, vision=14, ball_control=14, composure=12, interceptions=12, def_awareness=12)),
    "dm_anchor": _P("لاعب الارتكاز", "Anchor", ["CDM"], dict(interceptions=24, def_awareness=24, standing_tackle=20, strength=16, stamina=16)),
    "dm_winner": _P("مسترجع الكرات", "Ball Winner", ["CDM"], dict(standing_tackle=22, interceptions=20, stamina=16, strength=12, aggression=16, reactions=14)),
    "dm_dlp": _P("صانع اللعب المتأخر", "Deep-Lying Playmaker", ["CDM", "CM"], dict(vision=24, short_passing=22, long_passing=20, ball_control=18, composure=16)),
    "cm_b2b": _P("لاعب الوسط المتكامل", "Box-to-Box", ["CM"], dict(stamina=20, short_passing=14, long_passing=12, ball_control=14, dribbling=12, interceptions=14, long_shots=14)),
    "cm_adv": _P("لاعب الوسط المتقدم", "Advanced Midfielder", ["CM"], dict(vision=16, dribbling=16, ball_control=16, long_shots=14, short_passing=16, positioning=22)),
    "am_playmaker": _P("صانع الألعاب", "Advanced Playmaker", ["CAM"], dict(vision=22, short_passing=20, ball_control=18, dribbling=14, composure=14, agility=12)),
    "am_shadow": _P("المهاجم الظل", "Shadow Striker", ["CAM"], dict(finishing=24, positioning=22, acceleration=14, dribbling=12, reactions=14, long_shots=14)),
    "am_creator": _P("صانع اللعب الحر", "Free Creator", ["CAM"], dict(vision=24, ball_control=20, dribbling=18, composure=16, short_passing=22)),
    "w_touchline": _P("جناح الخط", "Touchline Winger", ["LW", "RW", "LM", "RM"], dict(acceleration=19, sprint_speed=19, dribbling=17, crossing=18, agility=15, curve=12)),
    "w_inside": _P("الجناح الداخل", "Inside Forward", ["LW", "RW", "LM", "RM"], dict(finishing=24, positioning=20, dribbling=16, acceleration=14, composure=12, long_shots=14)),
    "w_playmaker": _P("صانع اللعب الجناح", "Wide Playmaker", ["LW", "RW", "LM", "RM"], dict(vision=22, crossing=18, short_passing=16, ball_control=14, dribbling=14, long_passing=16)),
    "st_poacher": _P("القناص", "Poacher", ["ST"], dict(finishing=25, positioning=20, reactions=14, composure=16, acceleration=10, sprint_speed=10, ball_control=5)),
    "st_target": _P("المهاجم المحطة", "Target Forward", ["ST"], dict(strength=20, heading_accuracy=22, jumping=16, ball_control=14, finishing=16, aggression=12)),
    "st_complete": _P("المهاجم المتكامل", "Complete Forward", ["ST"], dict(finishing=18, positioning=16, sprint_speed=12, dribbling=12, short_passing=12, ball_control=14, strength=16)),
    "st_false9": _P("المهاجم الوهمي", "False Nine", ["ST", "CAM"], dict(vision=20, short_passing=20, ball_control=18, dribbling=16, composure=14, positioning=12)),
    "balanced": _P("التطوير المتوازن", "Balanced Development", [], {}),
    "suggested": _P("مقترح", "Suggested", [], {}),
    "weakness": _P("معالجة نقاط الضعف", "Weakness Focus", [], {}),
}
DEFAULT_FOR = dict(GK="gk_reflex", CB="cb_stopper", LB="fb_attacking", RB="fb_attacking", CDM="dm_anchor", CM="cm_b2b",
                   CAM="am_playmaker", LM="w_touchline", RM="w_touchline", LW="w_inside", RW="w_inside", ST="st_complete")


def plans_for(pos, alts=()):
    out = [k for k, v in PLANS.items() if pos in v["pos"]]
    out += [k for k, v in PLANS.items() if k not in out and any(a in v["pos"] for a in alts)]
    return ["suggested"] + out + ["balanced", "weakness"]


def weights(plan, pos, attrs):
    """{attr: percent} summing to ~100 for the plan, resolved for this player."""
    if plan == "balanced":
        w = {A.ATTRS[i]: x for i, x in enumerate(A.WEIGHTS[pos]) if x >= 1.5}
    elif plan == "suggested":
        ovr = A.ovr_at(attrs, pos)
        w = {}
        for i, x in enumerate(A.WEIGHTS[pos]):
            if x >= 1.5:
                gap = max(0, ovr + 7 - attrs[i])
                if gap > 0:
                    w[A.ATTRS[i]] = x * (gap + 3)
        if not w:
            w = {A.ATTRS[i]: x for i, x in enumerate(A.WEIGHTS[pos]) if x >= 1.5}
        w = dict(sorted(w.items(), key=lambda kv: -kv[1])[:8])
    elif plan == "weakness":
        ovr = A.ovr_at(attrs, pos)
        w = {}
        for i, x in enumerate(A.WEIGHTS[pos]):
            if x >= 1.5:
                gap = max(0, ovr + 4 - attrs[i])
                if gap > 0:
                    w[A.ATTRS[i]] = x * gap
        if not w:
            w = {A.ATTRS[i]: x for i, x in enumerate(A.WEIGHTS[pos]) if x >= 1.5}
        top = sorted(w.items(), key=lambda kv: -kv[1])[:6]
        w = dict(top)
    else:
        w = dict(PLANS[plan]["w"])
    t = sum(w.values()) or 1
    return {k: v * 100.0 / t for k, v in w.items()}


def tier(pct):
    return "primary" if pct >= 18 else "secondary" if pct >= 12 else "supporting"


# ------------------------------------------------------------------ storage
def ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS dev_state(player_id INTEGER PRIMARY KEY, plan TEXT, intensity TEXT, style TEXT, last_week TEXT, "
                "last_change TEXT, last_gain TEXT, xp TEXT, decay TEXT, events TEXT, snap TEXT)")


def _setting(con, k, d=None):
    return json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}").get(k, d)


def _put(con, k, v):
    s = json.loads(con.execute("SELECT settings FROM career_info").fetchone()[0] or "{}")
    s[k] = v
    con.execute("UPDATE career_info SET settings=?", (json.dumps(s, ensure_ascii=False),))


def _squad(con):
    from . import db
    cid = con.execute("SELECT club_id FROM career_info").fetchone()[0]
    from . import academy
    return db.squad(con, cid) + academy.members(con)


def _age(p, season):
    return season - int(p["birth_date"][:4])


def _row(con, p, seed, today):
    ensure(con)
    r = con.execute("SELECT * FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()
    if r:
        return dict(r)
    rng = random.Random(f"{seed}:{p['id']}:devstyle")
    style = rng.choices([k for k, _ in _STYLE_W], [w for _, w in _STYLE_W])[0]   # stored once, never regenerated
    row = dict(player_id=p["id"], plan=DEFAULT_FOR.get(p["pos"], "balanced"), intensity="standard", style=style, last_week=today,
               last_change=None, last_gain=None, xp="{}", decay="{}", events="[]", snap=json.dumps(dict(date=today, ovr=p["ovr"], attrs=list(A.unpack(p["attrs"])))))
    con.execute("INSERT INTO dev_state VALUES(:player_id,:plan,:intensity,:style,:last_week,:last_change,:last_gain,:xp,:decay,:events,:snap)", row)
    return row


# ------------------------------------------------------------------ factors
def _recent(con, pid, today):
    """(share of available minutes, avg rating, appearances) over the last 8 weeks."""
    d0 = (date.fromisoformat(today) - timedelta(days=56)).isoformat()
    r = con.execute("SELECT COALESCE(SUM(m.minutes),0),COALESCE(AVG(NULLIF(m.rating,0)),0),COUNT(*) FROM match_player_stats m JOIN fixtures f ON f.id=m.fixture_id "
                    "WHERE m.player_id=? AND f.date>? AND f.date<=?", (pid, d0, today)).fetchone()
    cid = con.execute("SELECT club_id FROM career_info").fetchone()[0]
    n = con.execute("SELECT COUNT(*) FROM fixtures WHERE played=1 AND (home_id=? OR away_id=?) AND date>? AND date<=?", (cid, cid, d0, today)).fetchone()[0]
    return (r[0] / (90.0 * n) if n else 0.5), r[1], r[2]


def factors(p, row, season, share, rating, apps):
    age = _age(p, season)
    gk = p["pos"] == "GK"
    sty = STYLES[row["style"]]
    eage = age + sty[1]
    f_age = age_factor(eage, gk)
    f_pt = _tab(PT_FACTOR, share)
    f_perf = _tab(PERF_FACTOR, rating) if apps >= 3 and rating else 1.0
    f_int = INTENS[row["intensity"]][1]
    gap = p["potential"] - p["ovr"]
    f_pot = _tab(POT_FACTOR, gap)
    if gap < -1:
        f_pot = 0.3                       # beyond the ceiling: almost stalled
    f_inj = 0.6 if p["injury_days"] > 0 else 1.0
    total = max(0.45, min(1.65, f_age * f_pt * f_perf * f_int * f_pot * f_inj))
    return dict(age=age, eff_age=round(eage, 1), f_age=f_age, f_pt=f_pt, f_perf=f_perf, f_int=f_int, f_pot=f_pot, f_inj=f_inj, total=round(total, 3),
                points=round(BASE * total, 2), share=round(share, 2), rating=round(rating, 2) if rating else None, apps=apps)


def _tilt_for(attr, age, style):
    sty = STYLES[style]
    return _tab(_TILT[GROUP[attr]], age + sty[1] + sty[2].get(GROUP[attr], 0.0))


def _eff_age_for(attr, age, style):
    s = STYLES[style]
    return age + s[1] + s[2].get(GROUP[attr], 0.0)


def _decline_rate(attr, age, style):
    ea = _eff_age_for(attr, age, style)
    over = ea - _DECLINE_START[GROUP[attr]]
    return max(0.0, over + 1) * DECLINE_PER_YEAR if over >= 0 else 0.0


# ------------------------------------------------------------------ the weekly tick
def tick_player(con, p, row, season, today, weeks, fac, seed):
    """Apply `weeks` game weeks to one player. Returns (new_attrs list, events)."""
    attrs = list(A.unpack(p["attrs"]))
    xp, dec = json.loads(row["xp"] or "{}"), json.loads(row["decay"] or "{}")
    w = {k: v * 0.8 for k, v in weights(row["plan"], p["pos"], attrs).items()}
    for k, v in weights("balanced", p["pos"], attrs).items():       # 20% general training keeps the player well rounded
        w[k] = w.get(k, 0.0) + v * 0.2
    events = []
    age = fac["age"]
    for _ in range(weeks):
        pts = BASE * fac["total"] * XP_SCALE * (0.5 if p["pos"] == "GK" else 1.0)     # keeper ratings sit on few attributes: scale down
        for a, pct in w.items():
            i = A.IDX[a]
            if attrs[i] >= 99:
                continue
            xp[a] = xp.get(a, 0.0) + pts * pct / 100.0 * _tilt_for(a, age, row["style"])
            while attrs[i] < 99 and xp[a] >= cost(attrs[i]):
                xp[a] -= cost(attrs[i])
                attrs[i] += 1
                events.append((today, a, attrs[i] - 1, attrs[i]))
        for a in A.ATTRS:
            if (a.startswith("gk_")) != (p["pos"] == "GK"):
                continue
            rate = _decline_rate(a, age, row["style"])
            if rate:
                dec[a] = dec.get(a, 0.0) + rate
                if dec[a] >= DECLINE_COST and attrs[A.IDX[a]] > 20:
                    dec[a] -= DECLINE_COST
                    attrs[A.IDX[a]] -= 1
                    events.append((today, a, attrs[A.IDX[a]] + 1, attrs[A.IDX[a]]))
    row["xp"], row["decay"] = json.dumps({k: round(v, 4) for k, v in xp.items()}), json.dumps({k: round(v, 4) for k, v in dec.items()})
    return attrs, events


def process(con, max_weeks=30):
    """Apply every full game week that has passed since the last tick, exactly once. Safe to call any number of times."""
    from . import play as P
    info = con.execute("SELECT season,seed,cur_date FROM career_info").fetchone()
    today = info["cur_date"]
    ensure(con)
    last = _setting(con, "dev_last")
    if not last:
        _put(con, "dev_last", today)
        con.commit()
        return 0
    weeks = (date.fromisoformat(today) - date.fromisoformat(last)).days // 7
    if weeks <= 0:
        return 0
    weeks = min(weeks, max_weeks)
    new_last = (date.fromisoformat(last) + timedelta(days=7 * (((date.fromisoformat(today) - date.fromisoformat(last)).days // 7)))).isoformat()
    changed = 0
    with con:
        for p in _squad(con):
            row = _row(con, p, info["seed"], last)
            sh, rt, ap = _recent(con, p["id"], today)
            fac = factors(p, row, info["season"], sh, rt, ap)
            attrs, ev = tick_player(con, p, row, info["season"], today, weeks, fac, info["seed"])
            evs = json.loads(row["events"] or "[]")
            if ev:
                ovr_before = p["ovr"]
                new_ovr = A.ovr_at(attrs, p["pos"]) if p["pos"] in A.WEIGHTS else p["ovr"]
                for d, a, f, t in ev:
                    evs.append(dict(date=d, attr=a, f=f, t=t))
                evs = evs[-15:]
                row["last_gain"] = today
                P.set_state(con, p["id"], attrs=A.pack(attrs), ovr=new_ovr, potential=max(p["potential"], new_ovr))
                changed += 1
            tw = INTENS[row["intensity"]]
            if row["intensity"] != "standard":
                P.set_state(con, p["id"], fitness=max(40, min(100, p["fitness"] + (-2 * weeks if row["intensity"] == "intensive" else 1 * weeks))))
            con.execute("UPDATE dev_state SET xp=?,decay=?,events=?,last_gain=?,last_week=? WHERE player_id=?",
                        (row["xp"], row["decay"], json.dumps(evs), row["last_gain"], today, p["id"]))
        _put(con, "dev_last", new_last)
        _maybe_report(con, info, today)
    return weeks


def _maybe_report(con, info, today):
    period = _setting(con, "dev_period", 12)
    last = _setting(con, "dev_report_date")
    if not last:
        _put(con, "dev_report_date", today)
        return
    if (date.fromisoformat(today) - date.fromisoformat(last)).days < period * 7:
        return
    rows = []
    for p in _squad(con):
        r = con.execute("SELECT snap FROM dev_state WHERE player_id=?", (p["id"],)).fetchone()
        if not r or not r[0]:
            continue
        snap = json.loads(r[0])
        cur = list(A.unpack(con.execute("SELECT attrs FROM v_player WHERE id=?", (p["id"],)).fetchone()[0]))
        ups = {A.ATTRS[i]: cur[i] - snap["attrs"][i] for i in range(len(cur)) if cur[i] != snap["attrs"][i]}
        ovr_now = con.execute("SELECT ovr FROM v_player WHERE id=?", (p["id"],)).fetchone()[0]
        tips = []
        if ovr_now >= p["potential"] - 1:
            tips.append("اقترب من سقف إمكاناته: جرّب خطة معالجة نقاط الضعف")
        if not ups:
            tips.append("لم يتقدم: زِد مشاركاته أو كثافة التدريب")
        rows.append(dict(id=p["id"], name=p.get("name_ar") or p["name"], ovr_from=snap["ovr"], ovr_to=ovr_now, ups=ups, tips=tips,
                         days=(date.fromisoformat(today) - date.fromisoformat(snap["date"])).days))
        con.execute("UPDATE dev_state SET snap=? WHERE player_id=?", (json.dumps(dict(date=today, ovr=ovr_now, attrs=cur)), p["id"]))
    reps = _setting(con, "dev_reports", [])
    reps.append(dict(date=today, weeks=period, rows=rows))
    _put(con, "dev_reports", reps[-12:])
    _put(con, "dev_report_date", today)


# ------------------------------------------------------------------ API helpers
def set_plan(con, pid, plan=None, intensity=None):
    info = con.execute("SELECT season,seed,cur_date FROM career_info").fetchone()
    p = next((x for x in _squad(con) if x["id"] == pid), None)
    if not p:
        raise ValueError("ليس من لاعبي فريقك")
    row = _row(con, p, info["seed"], info["cur_date"])
    with con:
        if plan and plan != row["plan"]:
            if plan not in PLANS:
                raise ValueError("bad plan")
            lc = row["last_change"]
            if lc and (date.fromisoformat(info["cur_date"]) - date.fromisoformat(lc)).days < SWITCH_COOLDOWN:
                left = SWITCH_COOLDOWN - (date.fromisoformat(info["cur_date"]) - date.fromisoformat(lc)).days
                raise ValueError(f"لا يمكن تغيير الخطة قبل {left} يوماً (منعاً للتبديل المتكرر)")
            con.execute("UPDATE dev_state SET plan=?,last_change=? WHERE player_id=?", (plan, info["cur_date"], pid))   # xp pools are kept
        if intensity:
            if intensity not in INTENS:
                raise ValueError("bad intensity")
            con.execute("UPDATE dev_state SET intensity=? WHERE player_id=?", (intensity, pid))
    return info_for(con, pid)


def info_for(con, pid, preview=None):
    info = con.execute("SELECT season,seed,cur_date FROM career_info").fetchone()
    p = next((x for x in _squad(con) if x["id"] == pid), None)
    if not p:
        return dict(error="ليس من لاعبي فريقك")
    with con:
        row = _row(con, p, info["seed"], info["cur_date"])
    sh, rt, ap = _recent(con, pid, info["cur_date"])
    fac = factors(p, row, info["season"], sh, rt, ap)
    attrs = list(A.unpack(p["attrs"]))
    shown = preview if preview in PLANS else row["plan"]
    xp, w = json.loads(row["xp"] or "{}"), {k: v * 0.8 for k, v in weights(shown, p["pos"], attrs).items()}
    pot = max(p["potential"], p["ovr"])
    avg = sum(w.values()) / max(1, len(w))
    rows = []
    for a, pct in sorted(w.items(), key=lambda kv: -kv[1]):
        v, c = attrs[A.IDX[a]], cost(attrs[A.IDX[a]])
        cur = xp.get(a, 0.0)
        rate = 0.8 * fac["points"] * XP_SCALE * (0.5 if p["pos"] == "GK" else 1.0) * pct / 100.0 * _tilt_for(a, fac["age"], row["style"])
        weeks = None if (rate <= 0.01 or v >= 99) else math.ceil(max(0.0, c - cur) / rate)
        rows.append(dict(attr=a, weight=round(pct, 1), tier=tier(pct), level=v, target=min(99, round(pot + (pct - avg) * 0.5)), xp=round(cur, 1), cost=round(c, 1),
                         pct=round(100 * cur / c), rate=round(rate, 2), weeks=weeks, group=GROUP[a]))
    pl = shown
    allpos = sorted(((q, A.ovr_at(attrs, q)) for q in A.WEIGHTS), key=lambda t: -t[1])
    own = {p["pos"], *[x for x in (p.get("pos2") or "").split(",") if x]}
    from . import talents as _T
    pls = [(q, A.ovr_at(attrs, q)) for q in [p["pos"]] + [x for x in own if x != p["pos"]]]
    pls += [t for t in sorted(((q, A.ovr_at(attrs, q)) for q in _T.ADJ.get(p["pos"], []) if q not in own), key=lambda t: -t[1]) if t[1] >= p["ovr"] - 4]
    positions = [dict(pos=q, ovr=v, natural=q in own) for q, v in pls[:4]]
    return dict(positions=positions, current_plan=row["plan"], previewing=shown != row["plan"], player_id=pid, name=p.get("name_ar") or p["name"], plan=pl, plan_ar=PLANS[pl]["ar"], plan_en=PLANS[pl]["en"], intensity=row["intensity"], intensity_ar=INTENS[row["intensity"]][0],
                style=row["style"], style_ar=STYLES[row["style"]][0], factors=fac, attrs=rows, last_gain=row["last_gain"], events=json.loads(row["events"] or "[]"),
                options=[dict(key=k, ar=PLANS[k]["ar"], en=PLANS[k]["en"]) for k in plans_for(p["pos"], (p.get("pos2") or "").split(","))],
                can_change_in=0 if not row["last_change"] else max(0, SWITCH_COOLDOWN - (date.fromisoformat(info["cur_date"]) - date.fromisoformat(row["last_change"])).days),
                stalled=fac["points"] * 1.0 <= 0.01, ovr=p["ovr"], potential=p["potential"], age=fac["age"], pos=p["pos"],
                group_tilt={g: _tab(_TILT[g], fac["age"] + STYLES[row["style"]][1] + STYLES[row["style"]][2].get(g, 0.0)) for g in _TILT})


def overview(con):
    info = con.execute("SELECT season,seed,cur_date FROM career_info").fetchone()
    out = []
    with con:
        for p in _squad(con):
            row = _row(con, p, info["seed"], info["cur_date"])
            out.append(dict(id=p["id"], name=p.get("name_ar") or p["name"], pos=p["pos"], age=_age(p, info["season"]), ovr=p["ovr"], potential=p["potential"],
                            plan=row["plan"], plan_ar=PLANS[row["plan"]]["ar"], intensity=row["intensity"], intensity_ar=INTENS[row["intensity"]][0],
                            style_ar=STYLES[row["style"]][0], last_gain=row["last_gain"]))
    return dict(players=sorted(out, key=lambda x: -x["ovr"]), period=_setting(con, "dev_period", 12), reports=list(reversed(_setting(con, "dev_reports", []))),
                plans={k: dict(ar=v["ar"], en=v["en"], pos=v["pos"]) for k, v in PLANS.items()})


def set_period(con, weeks):
    if int(weeks) not in PERIODS:
        raise ValueError("bad period")
    with con:
        _put(con, "dev_period", int(weeks))
    return int(weeks)
