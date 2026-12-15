# -*- coding: utf-8 -*-
"""
euroleague_update.py - דשבורד היורוליג: משיכת נתונים מה-API הרשמי של היורוליג,
חישוב טבלה, כושר, רצפים ומובילים, בניית HTML ופתיחתו בכרום.

הרצה:
    python euroleague_update.py                  # העונה הנוכחית
    python euroleague_update.py --season 2026-27
    python euroleague_update.py --no-open

דרישות:
    pip install requests tzdata

קבצים (באותה תיקייה):
    euroleague_template.html          - התבנית
    euroleague_dashboard.html         - הפלט
    euroleague_data.json              - הנתונים המחושבים
    euroleague_games_cache.json       - מטמון סטטיסטיקות משחק (כל משחק נמשך פעם אחת; האחרונים מתרעננים)
    euroleague_standings_cache.json   - מטמון הטבלה הרשמית אחרי כל מחזור (למרוץ הטבלה)

מקור הנתונים:
    api-live.euroleague.net - ה-API הציבורי שמזין את אתר היורוליג. מחזיר JSON, בלי מפתח ובלי הרשמה.
      /v2/competitions/E/seasons/E2026/games                  כל משחקי העונה (לוח, תוצאות, רבעים, קהל)
      /v2/competitions/E/seasons/E2026/games/{code}/stats     סטטיסטיקת משחק מלאה
      /v2/competitions/E/seasons/E2026/clubs                  קבוצות וסמלים
      /v3/competitions/E/seasons/E2026/rounds/{n}/basicstandings   הטבלה הרשמית אחרי מחזור n
    הריצה הראשונה מושכת בקשה אחת לכל משחק שהסתיים, בקצב של בקשה בשנייה (ה-API חוסם פניות מהירות מזה).
    אחר כך נמשכים רק משחקים חדשים. ריצה שנקטעה ממשיכה מהמקום שבו נעצרה, כי המטמון נשמר תוך כדי.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

# ---------------------------------------------------------------- הגדרות
COMPETITION = "E"             # E = יורוליג, U = יורוקאפ
REQUEST_DELAY = 1.0           # שניות בין בקשות (ה-API חוסם זמנית, בשגיאה 429, כשפונים אליו מהר מדי)
RATE_LIMIT_WAIT = 30          # שניות המתנה אחרי שגיאת 429, אם השרת לא מציין זמן אחר
TIMEOUT = 60
FORM_WINDOW = 10              # חלון הכושר (משחקים)
ROLLING_MIN = 4               # מינימום משחקים להצגת ממוצע מתגלגל
REFRESH_DAYS = 3              # משחקים מהימים האחרונים נמשכים מחדש (תיקוני סטטיסטיקה)
LEADERS_MIN_GP_SHARE = 0.5    # רף מובילי הליגה: 50% ממשחקי הקבוצה
PLAYOFF_SPOTS, PLAYIN_SPOTS = 6, 10   # 1-6 פלייאוף, 7-10 פליי-אין
HOME_COUNTRY = "ISR"          # שחקנים מהמדינה הזאת מרוכזים בלוח "הישראלים"
HIGHLIGHT_TEAMS = ["TEL", "HTA"]      # קבוצות שמודגשות בטבלה
HIGHLIGHT_PLAYER_ID = None    # קוד שחקן להדגשה בטבלאות (מופיע בכתובת דף השחקן בדשבורד), או None

# שם בעברית וצבע מועדון לפי קוד הקבוצה ב-API. קבוצה שלא מופיעה כאן מוצגת בשמה האנגלי ובצבע ברירת המחדל.
CLUBS = {
    "IST": ("אנדולו אפס", "#1D3F8F"), "MIL": ("מילאנו", "#E4002B"), "BES": ("בשיקטאש", "#1A1A1A"),
    "RED": ("הכוכב האדום", "#D10A11"), "DUB": ("דובאי", None), "BAR": ("ברצלונה", "#A50044"),
    "MUN": ("באיירן מינכן", "#DC052D"), "ULK": ("פנרבחצ'ה", "#0C2C5E"), "HTA": ("הפועל תל אביב", "#D0131B"),
    "BAS": ("באסקוניה", "#14284B"), "ASV": ("וילרבאן", None), "TEL": ("מכבי תל אביב", "#F6C500"),
    "OLY": ("אולימפיאקוס", "#D2122E"), "PAN": ("פנאתינייקוס", "#00703C"), "PRS": ("פריז", None),
    "PAR": ("פרטיזן", "#1A1A1A"), "MAD": ("ריאל מדריד", "#C9A24B"), "PAM": ("ולנסיה", "#F08300"),
    "VIR": ("וירטוס בולוניה", "#1A1A1A"), "ZAL": ("ז'לגיריס", "#00693E"),
    "MCO": ("מונאקו", "#D4002A"), "BER": ("אלבה ברלין", "#00338D"),
}

API = "https://api-live.euroleague.net"
IL_TZ = ZoneInfo("Asia/Jerusalem")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json",
}
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
]

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = BASE_DIR / "euroleague_template.html"
OUTPUT_HTML = BASE_DIR / "euroleague_dashboard.html"
OUTPUT_JSON = BASE_DIR / "euroleague_data.json"
GAMES_CACHE = BASE_DIR / "euroleague_games_cache.json"
STANDINGS_CACHE = BASE_DIR / "euroleague_standings_cache.json"
DATA_MARKER = "/*__EL_DATA__*/null"
CACHE_VERSION = 1

# שדות הסטטיסטיקה ב-API -> המפתחות הפנימיים, בסדר שבו הם נשמרים
BOX_MAP = [("min", "timePlayed"), ("pts", "points"), ("m2", "fieldGoalsMade2"), ("a2", "fieldGoalsAttempted2"),
           ("m3", "fieldGoalsMade3"), ("a3", "fieldGoalsAttempted3"), ("mft", "freeThrowsMade"), ("aft", "freeThrowsAttempted"),
           ("dr", "defensiveRebounds"), ("orb", "offensiveRebounds"), ("tr", "totalRebounds"), ("pf", "foulsCommited"),
           ("fd", "foulsReceived"), ("st", "steals"), ("to", "turnovers"), ("ast", "assistances"), ("bk", "blocksFavour"),
           ("bka", "blocksAgainst"), ("val", "valuation"), ("pm", "plusMinus")]
BOX_NUM = [k for k, _ in BOX_MAP]
# נתוני הקבוצה שנשמרים לכל משחק (לניתוח "מחוץ לשגרה")
TSTAT_FIELDS = ["pts", "m2", "a2", "m3", "a3", "mft", "aft", "dr", "orb", "tr", "pf", "st", "to", "ast", "bk", "val"]


class ApiError(RuntimeError):
    """תשובת ה-API לא במבנה שהסקריפט מצפה לו."""


class RateLimited(RuntimeError):
    """ה-API ממשיך להחזיר 429 גם אחרי המתנות."""


# ================================================================ המרת תשובות ה-API (בלי רשת)
_KEEP_UPPER = {"II", "III", "IV", "TJ", "PJ", "DJ", "RJ", "AJ", "CJ", "JJ", "KC", "JD", "JT", "BJ", "OG"}


def _cap(tok):
    up = tok.upper().strip()
    if not up:
        return ""
    if up.rstrip(".") in ("JR", "SR"):
        return up[0] + up[1:].lower()
    if up in _KEEP_UPPER or re.fullmatch(r"(?:[A-Z]\.)+", up):
        return up
    out = "-".join(re.sub(r"^Mc([a-z])", lambda m: "Mc" + m.group(1).upper(), p[:1] + p[1:].lower()) for p in up.split("-"))
    return re.sub(r"'([a-z])(?=[a-z])", lambda m: "'" + m.group(1).upper(), out)   # O'shae -> O'Shae


def person_name(raw):
    """'ALSTON JR. , DERRICK' -> 'Derrick Alston Jr.'"""
    raw = re.sub(r"\s+", " ", str(raw or "")).strip()
    if "," in raw:
        last, first = [x.strip() for x in raw.split(",", 1)]
        raw = f"{first} {last}".strip()
    return " ".join(_cap(t) for t in raw.split(" ") if t)


def _need(obj, key, where):
    if not isinstance(obj, dict) or key not in obj:
        raise ApiError(f"חסר השדה '{key}' ב{where}")
    return obj[key]


def conv_game(g):
    """רשומת משחק מה-API -> רשומה פנימית. התאריך והשעה מומרים לשעון ישראל."""
    local, road = _need(g, "local", "רשומת משחק"), _need(g, "road", "רשומת משחק")
    h, a = _need(_need(local, "club", "רשומת משחק"), "code", "רשומת משחק"), _need(_need(road, "club", "רשומת משחק"), "code", "רשומת משחק")
    when = None
    if g.get("utcDate"):
        when = datetime.fromisoformat(str(g["utcDate"]).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        when = when.astimezone(IL_TZ)
    elif g.get("date"):
        when = datetime.fromisoformat(str(g["date"]))
    played = bool(g.get("played")) and local.get("score") is not None and road.get("score") is not None
    out = {
        "id": int(_need(g, "gameCode", "רשומת משחק")), "r": int(g.get("round") or 0),
        "ph": (g.get("phaseType") or {}).get("code") or "RS",
        "d": when.strftime("%Y-%m-%d") if when else "", "t": when.strftime("%H:%M") if when and g.get("confirmedHour", True) else "",
        "tbd": 0 if g.get("confirmedDate", True) else 1,
        "arena": (g.get("venue") or {}).get("name", "").title(),
        "h": h, "a": a, "hp": int(local["score"]) if played else None, "ap": int(road["score"]) if played else None, "ot": 0,
    }
    if out["ph"] != "RS":
        out["rn"] = g.get("roundName") or (g.get("phaseType") or {}).get("name") or ""
    if played:
        def quarters(side):
            p = side.get("partials") or {}
            q = [p.get(f"partials{i}") for i in range(1, 5)]
            ex = p.get("extraPeriods") or {}
            q += [ex[k] for k in sorted(ex, key=lambda k: int(k) if str(k).isdigit() else 0)]
            return [int(x) for x in q if x is not None]
        qh, qa = quarters(local), quarters(road)
        if len(qh) >= 4 and len(qh) == len(qa) and sum(qh) == out["hp"] and sum(qa) == out["ap"]:
            out["q"] = [qh, qa]
            out["ot"] = len(qh) - 4
        if g.get("audience"):
            out["att"] = int(g["audience"])
    return out, {h: local["club"], a: road["club"]}


def conv_club(c):
    code = c["code"]
    he, color = CLUBS.get(code, (None, None))
    en = c.get("abbreviatedName") or c.get("editorialName") or c.get("name") or code
    return {"name": he or en, "en": en, "full": c.get("name") or en, "tv": c.get("tvCode") or code,
            "logo": (c.get("images") or {}).get("crest") or "", "color": color,
            "city": (c.get("city") or "").title(), "country": (c.get("country") or {}).get("code") or ""}


def conv_box(s, h, a):
    """תשובת /games/{code}/stats -> מבנה קומפקטי: לכל קבוצה מאמן, שורות שחקנים ושורת סיכום."""
    out = {"teams": {}, "bio": {}}
    for side, tid in (("local", h), ("road", a)):
        t = _need(s, side, "סטטיסטיקת משחק")
        total = _need(t, "total", "סטטיסטיקת משחק")
        for _, src in BOX_MAP:
            _need(total, src, "שורת הסיכום הקבוצתית")
        line = lambda st: [round((st.get(src) or 0) / 60, 1) if k == "min" else int(st.get(src) or 0) for k, src in BOX_MAP]
        players = []
        for p in _need(t, "players", "סטטיסטיקת משחק"):
            pl, st = _need(p, "player", "שורת שחקן"), _need(p, "stats", "שורת שחקן")
            pe = _need(pl, "person", "שורת שחקן")
            pid = str(_need(pe, "code", "שורת שחקן")).strip()
            num = str(pl.get("dorsal") if pl.get("dorsal") not in (None, "") else st.get("dorsal", "")).strip()
            players.append([pid, person_name(pe.get("name")), num, 1 if st.get("startFive") else 0] + line(st))
            cm = pe.get("height") or 0
            out["bio"][pid] = [(pl.get("positionName") or "")[:1].upper(), f"{cm / 100:.2f}" if cm else "",
                               str(pe.get("birthDate") or "")[:10], (pe.get("country") or {}).get("code") or ""]
        out["teams"][tid] = {"coach": person_name((t.get("coach") or {}).get("name")), "players": players, "tot": line(total)}
    return out


def conv_standings(s):
    rows = []
    for t in _need(s, "teams", "הטבלה הרשמית"):
        rows.append({"id": t["club"]["code"], "rank": int(t["position"]), "w": int(t["gamesWon"]), "l": int(t["gamesLost"]),
                     "q": 1 if t.get("qualified") else 0, "pf": t.get("pointsFor"), "pa": t.get("pointsAgainst")})
    return rows


# ================================================================ רשת + מטמון
class Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.last = 0.0
        self.n = 0

    def get(self, path, tries=3, optional=False):
        url = API + path
        limited = 0
        i = 0
        while True:
            gap = time.time() - self.last
            if gap < REQUEST_DELAY:
                time.sleep(REQUEST_DELAY - gap)
            self.last = time.time()
            try:
                r = self.s.get(url, timeout=TIMEOUT)
                self.n += 1
                if r.status_code == 429:                 # חסימת קצב: ממתינים כמה שהשרת מבקש וחוזרים לאותה בקשה
                    limited += 1
                    if limited > 4:
                        raise RateLimited(url)
                    ra = r.headers.get("Retry-After", "")
                    wait = min(int(ra), 300) if ra.isdigit() else RATE_LIMIT_WAIT * limited
                    print(f"  … ה-API ביקש להאט (429). ממתין {wait} שניות")
                    time.sleep(wait)
                    continue
                if r.status_code == 404 and optional:
                    return None
                r.raise_for_status()
                return r.json()
            except RateLimited:
                raise
            except Exception as e:  # noqa: BLE001
                i += 1
                print(f"  ! ניסיון {i} נכשל ({url}): {e}")
                if i >= tries:
                    raise
                time.sleep(3 * i)


def _load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
    except ValueError:
        return default


def season_year(season=None, today=None):
    """'2026-27' -> 2026 (קוד העונה ב-API הוא E + שנת הפתיחה)."""
    if season:
        m = re.match(r"E?(\d{4})", season.strip(), re.I)
        if m:
            return int(m.group(1))
        raise SystemExit("פורמט עונה לא מזוהה. דוגמה: --season 2026-27")
    today = today or date.today()
    return today.year if today.month >= 9 else today.year - 1


def fetch_all(year, today=None):
    today = today or datetime.now(IL_TZ).date()
    c = Client()
    base = f"/competitions/{COMPETITION}/seasons/{COMPETITION}{year}"
    print("מושך לוח משחקים ותוצאות...")
    raw = c.get(f"/v2{base}/games")
    rows = _need(raw, "data", "רשימת המשחקים") if isinstance(raw, dict) else raw
    if not rows:
        raise ApiError("רשימת המשחקים ריקה")
    if isinstance(raw, dict) and raw.get("total") and raw["total"] > len(rows):
        print(f"  ! התקבלו {len(rows)} משחקים מתוך {raw['total']}")
    games, clubs = [], {}
    for g in rows:
        cg, cl = conv_game(g)
        games.append(cg)
        clubs.update(cl)
    try:
        for cl in (c.get(f"/v2{base}/clubs") or {}).get("data", []):
            if cl.get("code") in clubs:
                clubs[cl["code"]] = {**clubs[cl["code"]], **cl}
    except Exception as e:  # noqa: BLE001
        print(f"  ! רשימת הקבוצות לא נמשכה ({e}) - ממשיך עם פרטי הקבוצות מלוח המשחקים")
    teams = {code: conv_club(cl) for code, cl in clubs.items()}
    done = [g for g in games if g["hp"] is not None]
    print(f"  {len(games)} משחקים, מתוכם {len(done)} הסתיימו")

    # ---- הטבלה הרשמית אחרי כל מחזור (מחזורים ישנים נשמרים במטמון)
    rs_rounds = sorted({g["r"] for g in done if g["ph"] == "RS"})
    cur = rs_rounds[-1] if rs_rounds else 0
    sc = _load_json(STANDINGS_CACHE, {})
    rounds = sc.get("rounds", {}) if sc.get("v") == CACHE_VERSION and sc.get("season") == year else {}
    need = [r for r in range(1, cur + 1) if str(r) not in rounds or r >= cur - 1]
    if need:
        print(f"מושך טבלה רשמית ל-{len(need)} מחזורים...")
    for r in need:
        try:
            s = c.get(f"/v3{base}/rounds/{r}/basicstandings", optional=True)
            if s:
                rounds[str(r)] = conv_standings(s)
        except RateLimited:
            print("  ! ה-API חוסם כרגע בקשות - ממשיך בלי שאר הטבלאות")
            break
        except Exception as e:  # noqa: BLE001
            print(f"  ! הטבלה של מחזור {r} לא נמשכה ({e})")
    STANDINGS_CACHE.write_text(json.dumps({"v": CACHE_VERSION, "season": year, "rounds": rounds}, ensure_ascii=False), encoding="utf-8")

    # ---- סטטיסטיקות משחק (מטמון)
    cache = _load_json(GAMES_CACHE, {})
    boxes = cache.get("games", {}) if cache.get("v") == CACHE_VERSION and cache.get("season") == year else {}
    fresh_from = (today - timedelta(days=REFRESH_DAYS)).isoformat()
    todo = [g for g in done if str(g["id"]) not in boxes or g["d"] >= fresh_from]
    todo.sort(key=lambda g: (str(g["id"]) in boxes, g["d"]))      # קודם משחקים שעוד לא במטמון, ואז ריענון האחרונים
    if todo:
        print(f"מושך סטטיסטיקה של {len(todo)} משחקים (~{max(1, round(len(todo) * (REQUEST_DELAY + 0.4) / 60))} דקות)...")
    save = lambda: GAMES_CACHE.write_text(json.dumps({"v": CACHE_VERSION, "season": year, "games": boxes}, ensure_ascii=False), encoding="utf-8")
    for k, g in enumerate(todo, 1):
        try:
            s = c.get(f"/v2{base}/games/{g['id']}/stats")
            boxes[str(g["id"])] = conv_box(s, g["h"], g["a"])
        except ApiError:
            raise
        except RateLimited:
            left = sum(1 for x in done if str(x["id"]) not in boxes)
            print(f"  ! ה-API חוסם כרגע בקשות. מה שנמשך נשמר במטמון; חסרה סטטיסטיקה של {left} משחקים. הרצה נוספת בעוד כמה דקות תשלים אותם.")
            break
        except Exception as e:  # noqa: BLE001
            print(f"  ! משחק {g['id']} לא נמשך ({e}) - ממשיך בלי הסטטיסטיקה שלו")
        if k % 20 == 0:
            save()
            print(f"  {k}/{len(todo)}")
    GAMES_CACHE.write_text(json.dumps({"v": CACHE_VERSION, "season": year, "games": boxes}, ensure_ascii=False), encoding="utf-8")
    print(f"  {c.n} בקשות ל-API")
    return games, teams, rounds, boxes


# ================================================================ חישוב
def _streak(wins):
    if not wins:
        return ["", 0]
    k = 0
    for x in reversed(wins):
        if x != wins[-1]:
            break
        k += 1
    return ["W" if wins[-1] else "L", k]


def _poss(t):
    """הערכת מספר ההתקפות מתוך שורת הסיכום הקבוצתית."""
    b = dict(zip(BOX_NUM, t))
    return b["a2"] + b["a3"] + 0.44 * b["aft"] - b["orb"] + b["to"]


def compute(games, team_info, rounds, boxes, year, now=None):
    now = now or datetime.now(IL_TZ)
    warnings = []
    K = {k: i for i, k in enumerate(BOX_NUM)}
    for g in games:
        g["st"] = 3 if g["hp"] is not None else 0
        box = boxes.get(str(g["id"]))
        g["box"] = 1 if g["st"] == 3 and box and g["h"] in box["teams"] and g["a"] in box["teams"] else 0
        if g["box"]:
            hp, ap = box["teams"][g["h"]]["tot"][K["pts"]], box["teams"][g["a"]]["tot"][K["pts"]]
            if (hp, ap) != (g["hp"], g["ap"]):
                warnings.append(f"משחק {g['id']}: בלוח המשחקים {g['hp']}-{g['ap']}, בסטטיסטיקה {hp}-{ap} (נלקח לוח המשחקים)")
    # נתוני קבוצה לכל משחק (שורת הסיכום מהסטטיסטיקה הרשמית) - בשביל הטאב "מחוץ לשגרה"
    tstat = {"f": TSTAT_FIELDS, "g": {}}
    for g in games:
        if g["box"]:
            bt = boxes[str(g["id"])]["teams"]
            tstat["g"][str(g["id"])] = {tid: [bt[tid]["tot"][K[k]] for k in TSTAT_FIELDS] for tid in (g["h"], g["a"])}
    games.sort(key=lambda g: (g["d"] or "9999", g["t"] or "99:99", g["id"]))
    finished = [g for g in games if g["st"] == 3 and g["hp"] != g["ap"]]
    rs = [g for g in finished if g["ph"] == "RS"]
    if not rs:
        raise RuntimeError("לא נמצאו משחקים שהסתיימו בעונה הזאת")

    ids = sorted(team_info)
    teams = {tid: dict(team_info[tid]) for tid in ids}

    # ---- יומני משחקים (עונה סדירה)
    logs = {tid: [] for tid in ids}
    for g in rs:
        logs[g["h"]].append({"d": g["d"], "opp": g["a"], "home": 1, "pts": g["hp"], "op": g["ap"], "r": g["r"], "id": g["id"]})
        logs[g["a"]].append({"d": g["d"], "opp": g["h"], "home": 0, "pts": g["ap"], "op": g["hp"], "r": g["r"], "id": g["id"]})
    w = {t: sum(r["pts"] > r["op"] for r in logs[t]) for t in ids}
    l = {t: len(logs[t]) - w[t] for t in ids}

    # ---- מיקום אחרי כל מחזור: הטבלה הרשמית, ואם היא חסרה - חישוב לפי ניצחונות והפרש סלים
    cur = max(g["r"] for g in rs)
    series_rounds = list(range(1, cur + 1))
    official = {int(r): {x["id"]: x for x in rows} for r, rows in rounds.items()}
    full = lambda r: r in official and sorted(x["rank"] for t, x in official[r].items() if t in teams) == list(range(1, len(ids) + 1))
    series = {tid: [] for tid in ids}
    computed_rounds = 0
    for r in series_rounds:
        if full(r):
            for t in ids:
                series[t].append(official[r][t]["rank"])
            continue
        computed_rounds += 1
        cw, cd = defaultdict(int), defaultdict(int)
        for g in rs:
            if g["r"] <= r:
                hw = g["hp"] > g["ap"]
                cw[g["h"]] += hw; cw[g["a"]] += not hw
                cd[g["h"]] += g["hp"] - g["ap"]; cd[g["a"]] += g["ap"] - g["hp"]
        gp = {t: sum(1 for x in logs[t] if x["r"] <= r) for t in ids}
        order = sorted(ids, key=lambda t: (-(cw[t] / gp[t] if gp[t] else 0), -cd[t], teams[t]["en"]))
        for i, t in enumerate(order, 1):
            series[t].append(i)
    table_ok = full(cur) and all((official[cur][t]["w"], official[cur][t]["l"]) == (w[t], l[t]) for t in ids)
    if full(cur) and not table_ok:
        warnings.append("הטבלה הרשמית לא תואמת למאזנים שחושבו מהמשחקים (ייתכן שהיא עוד לא עודכנה)")
    nobox = sum(1 for g in finished if not g["box"])
    if nobox:
        warnings.append(f"ל-{nobox} משחקים שהסתיימו אין עדיין סטטיסטיקה - נתוני השחקנים והדירוגים המתקדמים חלקיים. הרצה נוספת תשלים אותם")
    if computed_rounds:
        warnings.append(f"הטבלה הרשמית חסרה ל-{computed_rounds} מחזורים - המיקום בהם חושב לפי ניצחונות והפרש סלים")

    # ---- סיכומי קבוצה מהסטטיסטיקה (שלה ושל היריבות)
    own, opp, ng = defaultdict(lambda: [0] * len(BOX_NUM)), defaultdict(lambda: [0] * len(BOX_NUM)), defaultdict(int)
    coach = {}
    for g in rs:
        if not g["box"]:
            continue
        box = boxes[str(g["id"])]
        for tid, oid in ((g["h"], g["a"]), (g["a"], g["h"])):
            ng[tid] += 1
            own[tid] = [x + y for x, y in zip(own[tid], box["teams"][tid]["tot"])]
            opp[tid] = [x + y for x, y in zip(opp[tid], box["teams"][oid]["tot"])]
            if box["teams"][tid].get("coach"):
                coach[tid] = box["teams"][tid]["coach"]

    upcoming = [g for g in games if g["st"] != 3 and g["d"] and g["d"] >= (now.date() - timedelta(days=1)).isoformat()]

    for tid in ids:
        T, log = teams[tid], logs[tid]
        n = len(log)
        wins = [r["pts"] > r["op"] for r in log]
        diffs = [r["pts"] - r["op"] for r in log]
        T["w"], T["l"] = w[tid], l[tid]
        T["pct"] = round(T["w"] / n, 3) if n else 0.0
        T["pf"], T["pa"] = sum(r["pts"] for r in log), sum(r["op"] for r in log)
        T["ppg"] = round(T["pf"] / n, 1) if n else 0.0
        T["oppg"] = round(T["pa"] / n, 1) if n else 0.0
        T["seasonDiff"] = round(sum(diffs) / n, 1) if n else 0.0
        last = log[-FORM_WINDOW:]
        lw = sum(r["pts"] > r["op"] for r in last)
        T["l10"] = f"{lw}-{len(last) - lw}"
        T["l10Diff"] = round(sum(r["pts"] - r["op"] for r in last) / len(last), 1) if last else 0.0
        l5 = log[-5:]
        T["l5Diff"] = round(sum(r["pts"] - r["op"] for r in l5) / len(l5), 1) if l5 else 0.0
        T["delta"] = round(T["l5Diff"] - T["seasonDiff"], 1)
        T["last10"] = ["W" if x else "L" for x in wins[-FORM_WINDOW:]]
        T["streak"] = _streak(wins)
        hw_, aw_ = [r for r in log if r["home"]], [r for r in log if not r["home"]]
        T["homeRec"] = f"{sum(r['pts'] > r['op'] for r in hw_)}-{sum(r['pts'] < r['op'] for r in hw_)}"
        T["roadRec"] = f"{sum(r['pts'] > r['op'] for r in aw_)}-{sum(r['pts'] < r['op'] for r in aw_)}"
        T["rankSeries"] = series[tid]
        T["rank"] = series[tid][-1]
        T["rankChange"] = (series[tid][-2] - series[tid][-1]) if len(series[tid]) > 1 else 0
        T["qualified"] = official[cur][tid]["q"] if full(cur) else 0
        # הפרש הסלים של הטבלה הרשמית: משחק שהגיע להארכה נספר בה לפי התוצאה בתום הזמן החוקי
        o = official[cur][tid] if table_ok else {}
        T["tdiff"] = o["pf"] - o["pa"] if o.get("pf") is not None and o.get("pa") is not None else T["pf"] - T["pa"]
        T["rolling"] = [None if i + 1 < ROLLING_MIN else round(sum(diffs[max(0, i - 4): i + 1]) / len(diffs[max(0, i - 4): i + 1]), 1)
                        for i in range(n)]
        T["log"] = [[r["d"], r["opp"], r["home"], r["pts"], r["op"], r["r"], r["id"]] for r in log]
        T["upcoming"] = [[g["d"], g["t"], g["a"] if g["h"] == tid else g["h"], 1 if g["h"] == tid else 0, g["r"], g["tbd"]]
                         for g in upcoming if tid in (g["h"], g["a"])][:6]
        T["coach"] = coach.get(tid, "")
        if ng[tid]:
            o, p = dict(zip(BOX_NUM, own[tid])), dict(zip(BOX_NUM, opp[tid]))
            poss, oposs = _poss(own[tid]), _poss(opp[tid])
            pct = lambda m, a: round(100 * m / a, 1) if a else None
            pg = lambda v: round(v / ng[tid], 1)
            T["stats"] = {"g": ng[tid], "fg2": pct(o["m2"], o["a2"]), "fg3": pct(o["m3"], o["a3"]), "ft": pct(o["mft"], o["aft"]),
                          "m3": pg(o["m3"]), "tr": pg(o["tr"]), "orb": pg(o["orb"]), "ast": pg(o["ast"]), "to": pg(o["to"]),
                          "st": pg(o["st"]), "bk": pg(o["bk"]), "val": pg(o["val"])}
            T["adv"] = {"off": [round(100 * o["pts"] / poss, 1) if poss else None],
                        "def": [round(100 * p["pts"] / oposs, 1) if oposs else None],
                        "pace": [round((poss + oposs) / 2 / ng[tid], 1)]}
            T["adv"]["net"] = [round(T["adv"]["off"][0] - T["adv"]["def"][0], 1)
                               if None not in (T["adv"]["off"][0], T["adv"]["def"][0]) else None]

    # ---- דירוג המדדים המתקדמים בליגה
    for key, asc in (("off", False), ("def", True), ("net", False), ("pace", False)):
        vals = sorted((teams[t]["adv"][key][0] for t in ids if teams[t].get("adv") and teams[t]["adv"][key][0] is not None), reverse=not asc)
        for t in ids:
            if teams[t].get("adv") and teams[t]["adv"][key][0] is not None:
                teams[t]["adv"][key].append(vals.index(teams[t]["adv"][key][0]) + 1)
            elif teams[t].get("adv"):
                teams[t]["adv"][key].append(None)

    # ---- שחקנים: סיכום עונתי + יומן משחקים (כל המשחקים שהסתיימו, כולל פלייאוף)
    tot, meta, bio, pr = {}, {}, {}, defaultdict(list)
    for g in finished:
        if not g["box"]:
            continue
        box = boxes[str(g["id"])]
        bio.update(box.get("bio") or {})
        for tid in (g["h"], g["a"]):
            best = None
            for p in box["teams"][tid]["players"]:
                pid, name, num, start, line = p[0], p[1], p[2], p[3], p[4:]
                if line[K["min"]] <= 0 and not any(line[K[k]] for k in ("pts", "tr", "ast", "pf")):
                    continue
                t = tot.setdefault(pid, [0, 0] + [0] * len(BOX_NUM))      # [משחקים, חמישיות, ...סכומים]
                t[0] += 1; t[1] += start
                for i, v in enumerate(line):
                    t[2 + i] += v
                meta[pid] = (name, tid, num)                               # הקבוצה האחרונה שבה שיחק
                pr[pid].append([g["id"], line[K["min"]], line[K["pts"]], line[K["m2"]], line[K["a2"]], line[K["m3"]], line[K["a3"]],
                                line[K["mft"]], line[K["aft"]], line[K["tr"]], line[K["ast"]], line[K["st"]], line[K["to"]],
                                line[K["bk"]], line[K["val"]], line[K["pm"]], start])
                if best is None or (line[K["pts"]], line[K["val"]]) > (best[2], best[3]):
                    best = [name, pid, line[K["pts"]], line[K["val"]]]
            g["ht" if tid == g["h"] else "at"] = best[:3] if best else None
    players = []
    for pid, t in tot.items():
        name, tid, num = meta[pid]
        b = bio.get(pid, ["", "", "", ""])
        players.append([pid, name, tid, num] + [round(x, 1) if isinstance(x, float) else x for x in t] + list(b))
    players.sort(key=lambda p: -p[4 + 2 + K["pts"]])

    # ---- המחזור שמוצג בדף הבית: זה ששוחקו בו הכי הרבה משחקים בימים האחרונים (משחק דחוי בודד לא "מחזיר" מחזור ישן)
    last_date = finished[-1]["d"]
    since = (date.fromisoformat(last_date) - timedelta(days=3)).isoformat()
    cnt = defaultdict(int)
    for g in finished:
        if g["d"] >= since:
            cnt[g["r"]] += 1
    last_round = max(cnt, key=lambda r: (cnt[r], r))
    for g in games:
        g.pop("box", None)
    return {
        "generated": now.strftime("%d/%m/%Y %H:%M"),
        "season": f"{year}-{str(year + 1)[-2:]}",
        "lastDate": last_date, "lastRound": last_round,
        "rounds": series_rounds, "totalRounds": max((g["r"] for g in games if g["ph"] == "RS"), default=cur),
        "roundNames": {str(g["r"]): g["rn"] for g in games if g.get("rn")},
        "window": FORM_WINDOW,
        "zones": {"playoff": PLAYOFF_SPOTS, "playin": PLAYIN_SPOTS},
        "officialRanks": bool(table_ok),
        "boxNum": BOX_NUM,
        "tstat": tstat,
        "teams": teams,
        "games": games,
        "players": players,
        "pr": pr,
        "leagueMinShare": LEADERS_MIN_GP_SHARE,
        "homeCountry": HOME_COUNTRY, "highlightTeams": HIGHLIGHT_TEAMS, "highlightId": HIGHLIGHT_PLAYER_ID,
        "warnings": warnings,
    }


# ================================================================ פלט
def finished_ids(data):
    """מזהי המשחקים שהסתיימו (להשוואה עם הריצה הקודמת)."""
    return {str(g.get("id")) for g in data.get("games", []) if g.get("st", 3) == 3 and g.get("id") is not None}


def write_outputs(data, open_browser=True, only_if_new=False):
    prev = None
    try:
        if OUTPUT_JSON.exists():
            prev = finished_ids(json.loads(OUTPUT_JSON.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        prev = None
    new = finished_ids(data) - (prev or set())
    OUTPUT_JSON.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
    if DATA_MARKER not in tpl:
        raise RuntimeError("סמן הנתונים לא נמצא בתבנית")
    OUTPUT_HTML.write_text(tpl.replace(DATA_MARKER, js), encoding="utf-8")
    print(f"נכתב: {OUTPUT_HTML}")
    print(f"משחקים חדשים מאז הריצה הקודמת: {len(new)}" if prev is not None else "ריצה ראשונה (אין נתונים קודמים להשוואה)")
    if open_browser and (not only_if_new or prev is None or new):
        open_in_chrome(OUTPUT_HTML)
    elif open_browser:
        print("אין משחקים חדשים - הדשבורד עודכן ולא נפתח")


def open_in_chrome(path):
    for c in CHROME_PATHS:
        exe = os.path.expandvars(c)
        if os.path.exists(exe):
            subprocess.Popen([exe, path.as_uri()])
            return
    for name in ("google-chrome", "chrome", "chromium"):
        try:
            webbrowser.get(name).open(path.as_uri())
            return
        except webbrowser.Error:
            pass
    webbrowser.open(path.as_uri())


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser(description="דשבורד היורוליג")
    ap.add_argument("--season", help="למשל 2026-27 (ברירת מחדל: העונה הנוכחית)")
    ap.add_argument("--no-open", action="store_true", help="לא לפתוח דפדפן בסיום")
    ap.add_argument("--open-if-new", action="store_true", help="לפתוח את הדשבורד רק אם נוספו משחקים שהסתיימו (לריצת הבוקר)")
    args = ap.parse_args()
    if not TEMPLATE_PATH.exists():
        sys.exit(f"חסר קובץ תבנית: {TEMPLATE_PATH}")
    year = season_year(args.season)
    print(f"עונה: {year}-{str(year + 1)[-2:]}")
    try:
        games, teams, rounds, boxes = fetch_all(year)
        data = compute(games, teams, rounds, boxes, year)
    except ApiError as e:
        sys.exit(f"\n[מבנה ה-API השתנה] {e}\nהדשבורד הקודם לא שונה. צריך לעדכן את פונקציות conv_* בסקריפט.")
    for wmsg in data["warnings"]:
        print("  ! " + wmsg)
    print(f"  {sum(1 for g in data['games'] if g['st'] == 3)} משחקים הסתיימו · מחזור אחרון: {data['lastRound']}"
          f" · {len(data['players'])} שחקנים עם סטטיסטיקה")
    write_outputs(data, open_browser=not args.no_open, only_if_new=args.open_if_new)
    el = time.time() - t0
    print(f"\nזמן ריצה כולל: {el:.1f} שניות ({el / 60:.2f} דקות)")


if __name__ == "__main__":
    main()
