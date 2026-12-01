"""Famous rivalries (keys = club names as in the source data). A derby adds tension: more variance, bigger morale swings."""
PAIRS = [
 ("Real Madrid CF", "FC Barcelona", "الكلاسيكو"), ("Real Madrid CF", "Atlético Madrid", "ديربي مدريد"),
 ("Sevilla FC", "Real Betis", "ديربي إشبيلية"), ("Athletic Bilbao", "Real Sociedad", "الديربي الباسكي"),
 ("FC Barcelona", "RCD Espanyol", "ديربي برشلونة"), ("Valencia CF", "Villarreal CF", "ديربي فالنسيا"),
 ("Celta de Vigo", "Deportivo de La Coruña", "ديربي غاليسيا"),
 ("AC Milan", "Inter Milan", "ديربي الغضب"), ("Juventus FC", "Torino F.C.", "ديربي تورينو"), ("Juventus FC", "Inter Milan", "ديربي إيطاليا"),
 ("AS Roma", "SS Lazio", "ديربي العاصمة"), ("SSC Napoli", "AS Roma", "ديربي الجنوب"), ("Genoa CFC", "UC Sampdoria", "ديربي جنوى"),
 ("Manchester United F.C.", "Manchester City F.C.", "ديربي مانشستر"), ("Liverpool F.C.", "Everton F.C.", "ديربي ميرسيسايد"),
 ("Arsenal F.C.", "Tottenham Hotspur F.C.", "ديربي شمال لندن"), ("Manchester United F.C.", "Liverpool F.C.", "الكلاسيكو الإنجليزي"),
 ("Chelsea F.C.", "Arsenal F.C.", "ديربي لندن"), ("Chelsea F.C.", "Tottenham Hotspur F.C.", "ديربي لندن"),
 ("West Ham United F.C.", "Millwall F.C.", "ديربي شرق لندن"), ("Newcastle United F.C.", "Sunderland A.F.C.", "ديربي تاين-وير"),
 ("Aston Villa F.C.", "Birmingham City F.C.", "ديربي الميدلاندز"), ("Sheffield United F.C.", "Leeds United F.C.", "ديربي يوركشاير"),
 ("Borussia Dortmund", "FC Schalke 04", "ديربي الرور"), ("FC Bayern Munich", "Borussia Dortmund", "دير كلاسيكر"),
 ("Hamburger SV", "FC St. Pauli", "ديربي هامبورغ"), ("Hertha BSC", "1. FC Union Berlin", "ديربي برلين"),
 ("1. FC Köln", "Borussia Mönchengladbach", "ديربي الراين"), ("Eintracht Frankfurt", "FSV Mainz 05", "ديربي الراين-ماين"),
 ("Olympique de Marseille", "Paris Saint-Germain F.C.", "الكلاسيكو الفرنسي"), ("Olympique Lyonnais", "AS Saint-Étienne", "ديربي الرون"),
 ("OGC Nice", "AS Monaco FC", "ديربي الريفييرا"), ("Lille OSC", "RC Lens", "ديربي الشمال"), ("FC Nantes", "Stade Rennais F.C.", "ديربي بريتاني"),
]
_IDX = {}


def derby_name(con, a, b):
    """Name of the rivalry between club ids a and b, or None."""
    if not _IDX.get("n") or _IDX.get("db") != id(con):
        names = {r[0]: r[1] for r in con.execute("SELECT id,name FROM world.clubs")} if _has(con) else {}
        by = {v: k for k, v in names.items()}
        _IDX["m"] = {frozenset((by[x], by[y])): t for x, y, t in PAIRS if x in by and y in by}
        _IDX["n"], _IDX["db"] = 1, id(con)
    return _IDX["m"].get(frozenset((a, b)))


def _has(con):
    try:
        con.execute("SELECT id,name FROM world.clubs LIMIT 1")
        return True
    except Exception:
        return False
