"""Transfer / loan list: the user lists a player (sale or loan) and AI clubs send offers that depend on his age and rating.
Sale offers use the normal negotiation flow (accept / reject / counter). Loan-out offers are simple: fee + the borrower pays the wage; he returns at rollover."""
import json
import random
from datetime import date

from . import db, negotiation as N, play as P

MAX_LISTED = 8
OFFER_DAYS = 10


def get(con):
    return P.get_setting(con, "listings", {}) or {}


def set_listing(con, pid, kind, price=None):
    info = con.execute("SELECT club_id FROM career_info").fetchone()
    if pid not in {p["id"] for p in db.squad(con, info["club_id"])}:
        raise ValueError("ليس من لاعبي فريقك")
    ls = get(con)
    if kind in ("sale", "loan"):
        if str(pid) not in ls and len(ls) >= MAX_LISTED:
            raise ValueError(f"الحد الأقصى {MAX_LISTED} لاعبين في القائمة")
        ls[str(pid)] = dict(kind=kind, price=int(price) if price else None)
    else:
        ls.pop(str(pid), None)
    P.put_setting(con, "listings", ls)
    return ls


def _club_strength(con):
    return {r[0]: r[1] for r in con.execute("SELECT club_id,AVG(ovr) FROM (SELECT club_id,ovr FROM v_player WHERE club_id IS NOT NULL ORDER BY ovr DESC) GROUP BY club_id")}


def _name(con, cid):
    r = con.execute("SELECT COALESCE(name_ar,name) FROM world.clubs WHERE id=?", (cid,)).fetchone()
    return r[0] if r else "?"


def loan_offers(con):
    return P.get_setting(con, "loan_offers", []) or []


def _cur(con):
    return con.execute("SELECT club_id,cur_date,seed,season FROM career_info").fetchone()


def generate_loans(con):
    info = _cur(con)
    open_, _ = P.window(info["cur_date"])
    ls = {int(k): v for k, v in get(con).items() if v["kind"] == "loan"}
    offers = [o for o in loan_offers(con) if (date.fromisoformat(info["cur_date"]) - date.fromisoformat(o["created"])).days <= OFFER_DAYS]
    if not open_ or not ls:
        P.put_setting(con, "loan_offers", offers)
        return
    rng = random.Random(f"{info['seed']}:{info['cur_date']}:loanout")
    if len(offers) < 3 and rng.random() < 0.45:
        sq = {p["id"]: p for p in db.squad(con, info["club_id"])}
        pool = [sq[i] for i in ls if i in sq and not any(o["pid"] == i for o in offers) and sq[i]["injury_days"] == 0]
        if pool:
            p = rng.choice(pool)
            age = info["season"] - int(p["birth_date"][:4])
            if age <= 30:                         # clubs rarely borrow older players
                strength = _club_strength(con)
                cands = [c for c, a in strength.items() if c != info["club_id"] and p["ovr"] - 14 <= a <= p["ovr"] - 1 + (3 if age <= 22 else 0)]
                if cands:
                    cid = rng.choice(cands)
                    pct = 0.07 if age <= 21 else 0.05 if age <= 27 else 0.03
                    fee = int(round(p["value"] * pct * rng.uniform(0.8, 1.2), -3))
                    offers.append(dict(id=int(info["season"]) * 100000 + len(offers) + rng.randint(1, 9999), pid=p["id"], club_id=cid, club=_name(con, cid), fee=fee,
                                       created=info["cur_date"], age=age, ovr=p["ovr"], name=p.get("name_ar") or p["name"]))
    P.put_setting(con, "loan_offers", offers)


def act_loan(con, oid, act):
    info = _cur(con)
    offers = loan_offers(con)
    o = next((x for x in offers if x["id"] == oid), None)
    if not o:
        raise ValueError("العرض لم يعد متاحاً")
    if act == "accept":
        if not P.window(info["cur_date"])[0]:
            raise ValueError("نافذة الانتقالات مغلقة")
        with con:
            row = con.execute("SELECT terms FROM deal_terms WHERE player_id=?", (o["pid"],)).fetchone() if _has(con) else None
            t = json.loads(row[0]) if row else {}
            t["loan_from"] = info["club_id"]
            con.execute("CREATE TABLE IF NOT EXISTS deal_terms(player_id INTEGER PRIMARY KEY, terms TEXT NOT NULL)")
            con.execute("INSERT INTO deal_terms VALUES(?,?) ON CONFLICT(player_id) DO UPDATE SET terms=excluded.terms", (o["pid"], json.dumps(t)))
            P.set_state(con, o["pid"], club_id=o["club_id"])
            f = N.get_finance(con, info["club_id"])
            N._set_finance(con, info["club_id"], f["transfer_budget"] + o["fee"])
        ls = get(con)
        ls.pop(str(o["pid"]), None)
        P.put_setting(con, "listings", ls)
    P.put_setting(con, "loan_offers", [x for x in offers if x["id"] != oid])


def _has(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE name='deal_terms'").fetchone() is not None


def loaned_out(con):
    info = _cur(con)
    out = []
    if not _has(con):
        return out
    for r in con.execute("SELECT player_id,terms FROM deal_terms").fetchall():
        t = json.loads(r[1])
        if t.get("loan_from") == info["club_id"]:
            p = con.execute("SELECT name,COALESCE(name_ar,name) n,club_id,ovr FROM v_player WHERE id=?", (r[0],)).fetchone()
            if p:
                out.append(dict(id=r[0], name=p["n"], club=_name(con, p["club_id"]), ovr=p["ovr"]))
    return out
