#!/usr/bin/env python3
"""Render the Kindle PW4 dashboard: 1072x1448, 8-bit grayscale, no alpha."""

import argparse
import json
import math
import os
import sys
import time
import textwrap
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import io

from PIL import Image, ImageDraw, ImageFont

W, H = 1072, 1448
MARGIN = 48
UK = ZoneInfo("Europe/London")
TEAM_ID = "393"
ENGLAND_ID = "448"

# Footer area on the right is left blank; the Kindle prints battery % there with fbink.
FOOTER_H = 56

WEATHER_CACHE_URL = "https://simeva.github.io/kindle-dashboard/weather.json"

URLS = {
    "weather": (
        "https://api.open-meteo.com/v1/forecast?latitude=51.7537&longitude=-0.4693"
        "&timezone=Europe%2FLondon"
        "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"
        "&wind_speed_unit=mph&forecast_days=4"
    ),
    "standings": "https://site.api.espn.com/apis/v2/sports/soccer/eng.1/standings",
    "results": "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/393/schedule",
    "fixtures": "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/393/schedule?fixture=true",
    "roster": "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/393/roster",
    "eng_results": "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/448/schedule",
    "eng_fixtures": "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/448/schedule?fixture=true",
    "bbc": "https://feeds.bbci.co.uk/sport/football/teams/nottingham-forest/rss.xml",
    "badge": "https://a.espncdn.com/i/teamlogos/soccer/500/393.png",
}

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


def font(size, bold=False, condensed=False):
    name = "DejaVuSans-Bold.ttf" if bold else ("DejaVuSansCondensed.ttf" if condensed else "DejaVuSans.ttf")
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


def fetch(url, retries=4):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "kindle-dashboard/1.0 (+https://github.com/simeva/kindle-dashboard)"},
    )
    delay = 2
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
            wait = delay
            ra = exc.headers.get("Retry-After") if exc.headers else None
            if ra and ra.isdigit():
                wait = max(wait, int(ra))
            print("WARN %s returned %s; retry in %ss" % (url.split("?", 1)[0], exc.code, wait), file=sys.stderr)
            time.sleep(wait)
            delay *= 2
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == retries - 1:
                raise
            print("WARN %s failed (%s); retry in %ss" % (url.split("?", 1)[0], exc, delay), file=sys.stderr)
            time.sleep(delay)
            delay *= 2


def fetch_json(url):
    return json.loads(fetch(url))


WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light showers", 81: "Showers", 82: "Heavy showers",
    85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunder + hail", 99: "Thunder + hail",
}


def parse_weather(d, fetched_at=None, stale=False):
    cur = d["current"]
    daily = d["daily"]
    days = []
    for i in range(1, 4):
        days.append({
            "day": datetime.strptime(daily["time"][i], "%Y-%m-%d").strftime("%a"),
            "desc": WMO.get(daily["weather_code"][i], "—"),
            "hi": round(daily["temperature_2m_max"][i]),
            "lo": round(daily["temperature_2m_min"][i]),
            "rain": daily["precipitation_probability_max"][i],
        })
    # Prefer Open-Meteo's observation time; fall back to when we fetched.
    obs = cur.get("time")
    if obs:
        as_of = datetime.fromisoformat(obs).replace(tzinfo=UK) if "T" in obs else fetched_at
        # Open-Meteo returns local time without offset when timezone=Europe/London
        if isinstance(as_of, str):
            as_of = datetime.strptime(obs, "%Y-%m-%dT%H:%M").replace(tzinfo=UK)
    else:
        as_of = fetched_at
    return {
        "temp": round(cur["temperature_2m"]),
        "feels": round(cur["apparent_temperature"]),
        "wind": round(cur["wind_speed_10m"]),
        "desc": WMO.get(cur["weather_code"], "—"),
        "code": cur["weather_code"],
        "is_day": bool(cur.get("is_day", 1)),
        "hi": round(daily["temperature_2m_max"][0]),
        "lo": round(daily["temperature_2m_min"][0]),
        "rain": daily["precipitation_probability_max"][0],
        "sunrise": daily["sunrise"][0][-5:],
        "sunset": daily["sunset"][0][-5:],
        "days": days,
        "as_of": as_of,
        "stale": stale,
        "raw": d,
    }


def get_weather():
    now = datetime.now(UK)
    try:
        d = fetch_json(URLS["weather"])
        return parse_weather(d, fetched_at=now, stale=False)
    except Exception as primary:
        print("WARN live weather failed: %s; trying cached weather.json" % primary, file=sys.stderr)
        try:
            cached = fetch_json(WEATHER_CACHE_URL)
            raw = cached.get("raw") or cached
            as_of = cached.get("as_of")
            wx = parse_weather(raw, fetched_at=now, stale=True)
            if as_of:
                try:
                    wx["as_of"] = datetime.fromisoformat(as_of)
                    if wx["as_of"].tzinfo is None:
                        wx["as_of"] = wx["as_of"].replace(tzinfo=UK)
                except ValueError:
                    pass
            return wx
        except Exception as secondary:
            raise RuntimeError("live and cached weather failed: %s / %s" % (primary, secondary))


def ordinal(n):
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return "%d%s" % (n, suffix)


def get_standing():
    d = fetch_json(URLS["standings"])
    for e in d["children"][0]["standings"]["entries"]:
        if e["team"]["id"] == TEAM_ID:
            s = {x["name"]: x.get("displayValue", "") for x in e["stats"]}
            return {
                "rank": s["rank"], "points": s["points"], "played": s["gamesPlayed"],
                "w": s["wins"], "d": s["ties"], "l": s["losses"],
                "gf": s["pointsFor"], "ga": s["pointsAgainst"], "gd": s["pointDifferential"],
            }
    raise ValueError("Forest not found in standings")


def get_leaders():
    d = fetch_json(URLS["roster"])
    players = []
    for a in d["athletes"]:
        st = {}
        for cat in (a.get("statistics") or {}).get("splits", {}).get("categories", []):
            for s in cat["stats"]:
                st[s["name"]] = int(s.get("value") or 0)
        name = a.get("shortName") or a["displayName"]
        if len(name) > 3 and name[1:3] == ". ":
            name = name[3:]
        players.append((name, st.get("totalGoals", 0), st.get("goalAssists", 0)))

    def top(idx):
        best = max((p[idx] for p in players), default=0)
        if best == 0:
            return None
        names = [p[0] for p in players if p[idx] == best]
        label = ", ".join(names[:2]) + (" +%d" % (len(names) - 2) if len(names) > 2 else "")
        return {"names": label, "count": best}

    return {"goals": top(1), "assists": top(2)}


def parse_date(s):
    for fmt in ("%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).astimezone(UK)
        except ValueError:
            pass
    raise ValueError(s)


def score_of(c):
    sc = c.get("score")
    if isinstance(sc, dict):
        return sc.get("displayValue", "?")
    return sc if sc is not None else "?"


def comp_label(event):
    name = (event.get("league") or {}).get("abbreviation") or (event.get("league") or {}).get("name") or ""
    low = name.lower()
    if "premier" in low:
        return "PL"
    if "fa cup" in low:
        return "FA Cup"
    if "league cup" in low or "carabao" in low or "efl" in low:
        return "EFL Cup"
    if "europa" in low:
        return "UEL"
    if "conference" in low:
        return "UECL"
    if "champions" in low:
        return "UCL"
    if "nations league" in low:
        return "UNL"
    if "world cup" in low:
        return "WC Qual" if "qual" in low else "World Cup"
    if "european championship" in low or "euro" in low:
        return "Euro Qual" if "qual" in low else "Euros"
    if "friendly" in low:
        return "Friendly"
    return name[:12]


def split_match(event, team_id):
    comp = event["competitions"][0]
    us = them = None
    for c in comp["competitors"]:
        if c["team"]["id"] == team_id:
            us = c
        else:
            them = c
    return comp, us, them


def venue(comp, us):
    if comp.get("neutralSite"):
        return "N"
    return "H" if us["homeAway"] == "home" else "A"


def get_results(url=URLS["results"], team_id=TEAM_ID):
    d = fetch_json(url)
    done = []
    for e in d["events"]:
        comp, us, them = split_match(e, team_id)
        if not comp["status"]["type"].get("completed"):
            continue
        a, b = score_of(us), score_of(them)
        try:
            ia, ib = int(float(a)), int(float(b))
            res = "W" if ia > ib else ("L" if ia < ib else "D")
            a, b = str(ia), str(ib)
        except ValueError:
            res = "?"
        done.append({
            "when": parse_date(e["date"]),
            "res": res, "score": "%s-%s" % (a, b),
            "opp": them["team"].get("shortDisplayName") or them["team"]["displayName"],
            "ha": venue(comp, us),
            "comp": comp_label(e),
        })
    done.sort(key=lambda x: x["when"])
    return done


def get_fixtures(url=URLS["fixtures"], team_id=TEAM_ID):
    d = fetch_json(url)
    now = datetime.now(UK)
    out = []
    for e in d["events"]:
        comp, us, them = split_match(e, team_id)
        when = parse_date(e["date"])
        if comp["status"]["type"].get("state") != "pre" or when < now:
            continue
        out.append({
            "when": when,
            "opp": them["team"].get("shortDisplayName") or them["team"]["displayName"],
            "ha": venue(comp, us),
            "comp": comp_label(e),
            "tbc": not e.get("timeValid", True),
        })
    out.sort(key=lambda x: x["when"])
    return out[:3]


def get_england():
    results = get_results(URLS["eng_results"], ENGLAND_ID)
    return {
        "last": results[-1] if results else None,
        "next": get_fixtures(URLS["eng_fixtures"], ENGLAND_ID),
    }


def get_badge(size=150):
    """Club crest flattened onto white as 8-bit grayscale (no alpha)."""
    src = Image.open(io.BytesIO(fetch(URLS["badge"]))).convert("RGBA")
    src.thumbnail((size, size), Image.LANCZOS)
    flat = Image.new("RGB", src.size, (255, 255, 255))
    flat.paste(src, mask=src.getchannel("A"))
    return flat.convert("L")


def get_headlines(n=3):
    root = ET.fromstring(fetch(URLS["bbc"]))
    items = []
    seen = set()
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        try:
            when = parsedate_to_datetime(it.findtext("pubDate")).astimezone(UK)
        except Exception:
            when = None
        items.append({"title": title, "when": when})
    items.sort(key=lambda x: x["when"] or datetime.min.replace(tzinfo=UK), reverse=True)
    return items[:n]


def safe(fn):
    try:
        return fn()
    except Exception as exc:
        print("WARN %s failed: %s" % (fn.__name__, exc), file=sys.stderr)
        return None


# ---------- drawing ----------

BLACK, DARK, MID, LIGHT, WHITE = 0, 60, 110, 200, 255


def rule(d, y, w=3):
    d.rectangle([MARGIN, y, W - MARGIN, y + w - 1], fill=BLACK)


def section_title(d, y, text):
    f = font(30, bold=True)
    d.text((MARGIN, y), text.upper(), font=f, fill=BLACK)
    return y + 40


def fit(d, text, f, max_w):
    if d.textlength(text, font=f) <= max_w:
        return text
    while text and d.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(d, text, f, max_w, max_lines):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=f) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit(d, lines[-1] + " …", f, max_w)
    return lines


def unavailable(d, y, what):
    d.text((MARGIN, y), "%s unavailable" % what, font=font(30), fill=MID)
    return y + 50


def icon_kind(code):
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if 51 <= code <= 57:
        return "drizzle"
    if code in (80, 81, 82):
        return "showers"
    if 61 <= code <= 67:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "thunder"
    return "cloud"


def draw_sun(d, cx, cy, r):
    for i in range(8):
        a = math.pi / 4 * i
        d.line([cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35,
                cx + math.cos(a) * r * 1.85, cy + math.sin(a) * r * 1.85], fill=BLACK, width=max(3, r // 6))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=BLACK)


def draw_moon(d, cx, cy, r):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=BLACK)
    o = int(r * 0.55)
    d.ellipse([cx - r + o, cy - r - o // 3, cx + r + o, cy + r - o // 3], fill=WHITE)


def draw_cloud(d, cx, cy, w, outline=6):
    """Cloud centred on (cx, cy), width w, drawn as a black outline filled white."""
    h = w * 0.55
    parts = lambda g: [
        ("e", [cx - w * 0.50 + g, cy - h * 0.05 + g, cx - w * 0.10 - g, cy + h * 0.50 - g]),
        ("e", [cx - w * 0.30 + g, cy - h * 0.50 + g, cx + w * 0.15 - g, cy + h * 0.30 - g]),
        ("e", [cx + w * 0.00 + g, cy - h * 0.25 + g, cx + w * 0.45 - g, cy + h * 0.50 - g]),
        ("r", [cx - w * 0.30 + g, cy + h * 0.10 + g, cx + w * 0.25 - g, cy + h * 0.50 - g]),
    ]
    for fill, g in ((BLACK, 0), (WHITE, outline)):
        for kind, box in parts(g):
            (d.ellipse if kind == "e" else d.rectangle)(box, fill=fill)
    d.rectangle([cx - w * 0.25, cy - h * 0.05, cx + w * 0.20, cy + h * 0.50 - outline], fill=WHITE)
    return cy + h * 0.50


def draw_weather_icon(d, cx, cy, size, code, is_day=True):
    kind = icon_kind(code)
    r = size // 5
    if kind == "clear":
        (draw_sun if is_day else draw_moon)(d, cx, cy, int(size * 0.26))
        return
    if kind == "fog":
        for i, frac in enumerate((0.9, 0.7, 0.9, 0.6)):
            yy = cy - size * 0.3 + i * size * 0.2
            d.line([cx - size * 0.4 * frac, yy, cx + size * 0.4 * frac, yy], fill=BLACK, width=8)
        return
    cloud_y = cy - size * 0.12 if kind not in ("cloud", "partly") else cy
    if kind in ("partly", "showers"):
        sx, sy = cx - size * 0.18, cloud_y - size * 0.18
        (draw_sun if is_day else draw_moon)(d, int(sx), int(sy), r)
    bottom = draw_cloud(d, cx + size * 0.05, cloud_y, size * 0.85)
    if kind in ("rain", "showers", "drizzle"):
        n, length = (3, size * 0.12) if kind == "drizzle" else (4, size * 0.22)
        for i in range(n):
            x = cx - size * 0.25 + i * size * 0.5 / max(1, n - 1)
            d.line([x + length * 0.35, bottom + 10, x, bottom + 10 + length], fill=BLACK, width=6)
    elif kind == "snow":
        for i in range(3):
            x, yy, s = cx - size * 0.22 + i * size * 0.22, bottom + 24 + (i % 2) * 14, 9
            for a in (0, 60, 120):
                t = math.radians(a)
                d.line([x - math.cos(t) * s, yy - math.sin(t) * s, x + math.cos(t) * s, yy + math.sin(t) * s],
                       fill=BLACK, width=4)
    elif kind == "thunder":
        x0, y0 = cx, bottom + 4
        d.polygon([(x0 + 6, y0), (x0 - 18, y0 + 34), (x0 - 2, y0 + 34), (x0 - 12, y0 + 62),
                   (x0 + 20, y0 + 22), (x0 + 4, y0 + 22), (x0 + 14, y0)], fill=BLACK)


def draw_weather(d, y, wx):
    y = section_title(d, y, "Hemel Hempstead")
    if not wx:
        return unavailable(d, y, "Weather") + 20
    draw_weather_icon(d, W - MARGIN - 72, y + 62, 150, wx["code"], wx["is_day"])
    big = font(150, bold=True)
    temp = "%d°" % wx["temp"]
    d.text((MARGIN - 6, y - 18), temp, font=big, fill=BLACK)
    x = MARGIN + d.textlength(temp, font=big) + 30
    d.text((x, y + 4), wx["desc"], font=font(46, bold=True), fill=BLACK)
    d.text((x, y + 60), "High %d°  Low %d°" % (wx["hi"], wx["lo"]), font=font(34), fill=DARK)
    d.text((x, y + 102), "Feels %d°  ·  Wind %d mph  ·  Rain today %s%%" % (wx["feels"], wx["wind"], wx["rain"]),
           font=font(28), fill=DARK)
    as_of = wx["as_of"].strftime("%H:%M") if wx.get("as_of") else "—"
    age = "as of %s" % as_of
    if wx.get("stale"):
        age += " (stale)"
    d.text((x, y + 138), "Sunrise %s  ·  Sunset %s  ·  %s" % (wx["sunrise"], wx["sunset"], age),
           font=font(28), fill=DARK)
    y += 180

    col_w = (W - 2 * MARGIN) // 3
    for i, day in enumerate(wx["days"]):
        x0 = MARGIN + i * col_w
        if i:
            d.line([x0, y + 6, x0, y + 118], fill=LIGHT, width=2)
        cx = x0 + 20
        d.text((cx, y), day["day"], font=font(34, bold=True), fill=BLACK)
        d.text((cx, y + 44), fit(d, day["desc"], font(28), col_w - 30), font=font(28), fill=BLACK)
        hilo = "%d° / %d°" % (day["hi"], day["lo"])
        d.text((cx, y + 82), hilo, font=font(32, bold=True), fill=BLACK)
        d.text((cx + d.textlength(hilo, font=font(32, bold=True)) + 18, y + 86), "%s%% rain" % day["rain"],
               font=font(26), fill=DARK)
    return y + 116


def result_box(d, x, y, res):
    box = [x, y, x + 46, y + 46]
    f = font(30, bold=True)
    if res == "W":
        d.rectangle(box, fill=BLACK)
        d.text((x + 23, y + 23), "W", font=f, fill=WHITE, anchor="mm")
    elif res == "L":
        d.rectangle(box, fill=LIGHT, outline=BLACK, width=3)
        d.text((x + 23, y + 23), "L", font=f, fill=BLACK, anchor="mm")
    else:
        d.rectangle(box, outline=BLACK, width=3)
        d.text((x + 23, y + 23), res, font=f, fill=BLACK, anchor="mm")


def draw_england_flag(d, x, y, w=54, h=34):
    d.rectangle([x, y, x + w, y + h], fill=WHITE, outline=BLACK, width=2)
    bar = max(6, h // 5)
    d.rectangle([x + w // 2 - bar // 2, y + 2, x + w // 2 + (bar - bar // 2), y + h - 2], fill=DARK)
    d.rectangle([x + 2, y + h // 2 - bar // 2, x + w - 2, y + h // 2 + (bar - bar // 2)], fill=DARK)


def draw_forest(img, d, y, st, results, fixtures, leaders, badge):
    y = section_title(d, y, "Nottingham Forest")
    if badge is not None:
        img.paste(badge, (W - MARGIN - badge.width, y - 6))
    if st:
        rank_f = font(120, bold=True)
        d.text((MARGIN - 4, y - 10), ordinal(st["rank"]), font=rank_f, fill=BLACK)
        x = MARGIN + d.textlength(ordinal(st["rank"]), font=rank_f) + 36
        d.text((x, y), "%s pts" % st["points"], font=font(52, bold=True), fill=BLACK)
        d.text((x, y + 66), "Played %s   W %s  D %s  L %s" % (st["played"], st["w"], st["d"], st["l"]),
               font=font(32), fill=BLACK)
        gd = st["gd"] if st["gd"].startswith(("-", "+")) or st["gd"] == "0" else "+" + st["gd"]
        d.text((x, y + 108), "Goals %s–%s   GD %s" % (st["gf"], st["ga"], gd), font=font(32), fill=BLACK)
        y += 156
    else:
        y = unavailable(d, y, "Table")

    if leaders:
        half = (W - 2 * MARGIN) // 2
        label_f, val_f = font(26), font(30, bold=True)
        for i, (key, label) in enumerate((("goals", "Top scorer (PL)"), ("assists", "Top assists (PL)"))):
            x0 = MARGIN + i * (half + 20)
            d.text((x0, y), label, font=label_f, fill=DARK)
            item = leaders.get(key)
            text = "%s  %d" % (item["names"], item["count"]) if item else "—"
            d.text((x0, y + 32), fit(d, text, val_f, half - 30), font=val_f, fill=BLACK)
        y += 76

    if results:
        form = results[-6:]
        d.text((MARGIN, y + 8), "Form (PL, last %d)" % len(form), font=font(26), fill=DARK)
        x = MARGIN + 260
        for r in form:
            result_box(d, x, y, r["res"])
            x += 58
        d.text((x + 8, y + 8), "oldest → newest", font=font(22), fill=MID)
        y += 60

    results = list(reversed(results[-3:])) if results else results

    col_w = (W - 2 * MARGIN) // 2
    left, right = MARGIN, MARGIN + col_w + 20
    d.text((left, y), "Last 3", font=font(30, bold=True), fill=DARK)
    d.text((right, y), "Next 3", font=font(30, bold=True), fill=DARK)
    d.line([MARGIN + col_w, y + 4, MARGIN + col_w, y + 244], fill=LIGHT, width=2)
    y0 = y + 40
    row = font(30)
    rowb = font(30, bold=True)
    small = font(24)

    if results:
        for i, r in enumerate(results):
            ry = y0 + i * 68
            result_box(d, left, ry, r["res"])
            d.text((left + 62, ry - 2), "%s  %s" % (r["score"], fit(d, r["opp"], row, col_w - 210)),
                   font=row, fill=BLACK)
            d.text((left + 62, ry + 36), "%s · %s · %s" % (r["when"].strftime("%a %-d %b"),
                                                           HA_NAMES[r["ha"]], r["comp"]),
                   font=small, fill=DARK)
    else:
        d.text((left, y0), "Unavailable", font=row, fill=MID)

    if fixtures:
        for i, f in enumerate(fixtures):
            ry = y0 + i * 68
            opp = "%s (%s)" % (f["opp"], f["ha"])
            d.text((right, ry - 2), fit(d, opp, rowb, col_w - 30), font=rowb, fill=BLACK)
            when = f["when"].strftime("%a %-d %b") + ("" if f["tbc"] else f["when"].strftime(" %H:%M"))
            d.text((right, ry + 36), "%s · %s" % (when, f["comp"]), font=small, fill=DARK)
    else:
        d.text((right, y0), "Unavailable", font=row, fill=MID)
    return y0 + 3 * 68 + 2


HA_NAMES = {"H": "Home", "A": "Away", "N": "Neutral"}


def draw_england(d, y, eng):
    # Centred on the same column as the weather icon and club crest; stays within the title row.
    draw_england_flag(d, W - MARGIN - 75 - 32, y, w=64, h=40)
    y = section_title(d, y, "England men")
    if not eng:
        return unavailable(d, y, "England")
    col_w = (W - 2 * MARGIN) // 2
    left, right = MARGIN, MARGIN + col_w + 20
    label_f, row, rowb, small = font(26), font(30), font(28, bold=True), font(24)
    d.text((left, y), "Last result", font=label_f, fill=DARK)
    d.text((right, y), "Next %d" % len(eng["next"]) if eng["next"] else "Next", font=label_f, fill=DARK)
    d.line([MARGIN + col_w, y + 4, MARGIN + col_w, y + 140], fill=LIGHT, width=2)

    r = eng["last"]
    if r:
        result_box(d, left, y + 36, r["res"])
        d.text((left + 62, y + 34), fit(d, "%s  %s (%s)" % (r["score"], r["opp"], r["ha"]), row, col_w - 80),
               font=row, fill=BLACK)
        d.text((left + 62, y + 72), "%s · %s" % (r["when"].strftime("%a %-d %b"), r["comp"]),
               font=small, fill=DARK)
    else:
        d.text((left, y + 36), "—", font=row, fill=MID)

    if eng["next"]:
        for i, f in enumerate(eng["next"]):
            ry = y + 34 + i * 36
            when = f["when"].strftime("%-d %b") + ("" if f["tbc"] else f["when"].strftime(" %H:%M"))
            meta = "%s · %s" % (when, f["comp"])
            gap = 14
            meta_w = d.textlength(meta, font=small)
            suffix = " (%s)" % f["ha"]
            name_max = right + col_w - 30 - right - gap - meta_w - d.textlength(suffix, font=rowb)
            opp = fit(d, f["opp"], rowb, name_max) + suffix
            d.text((right, ry), opp, font=rowb, fill=BLACK)
            d.text((right + d.textlength(opp, font=rowb) + gap, ry + 4), meta, font=small, fill=DARK)
    else:
        d.text((right, y + 36), "None scheduled", font=row, fill=MID)
    return y + 144


def draw_news(d, y, news):
    y = section_title(d, y, "Forest news · BBC Sport")
    if not news:
        return unavailable(d, y, "News")
    f = font(32)
    max_w = W - 2 * MARGIN - 34
    bottom = H - FOOTER_H - 12
    for item in news:
        lines = wrap(d, item["title"], f, max_w, 2)
        if y + 40 * len(lines) > bottom:
            break
        d.rectangle([MARGIN, y + 16, MARGIN + 11, y + 27], fill=BLACK)
        for ln in lines:
            d.text((MARGIN + 34, y), ln, font=f, fill=BLACK)
            y += 40
        y += 12
    return y


def draw_footer(d, updated):
    y = H - FOOTER_H
    d.rectangle([0, y - 2, W, y], fill=BLACK)
    d.text((MARGIN, y + FOOTER_H // 2), "Updated %s" % updated.strftime("%H:%M"), font=font(28), fill=BLACK,
           anchor="lm")
    # Right half deliberately blank (white) for the Kindle's battery overlay.


def render_dashboard(now):
    wx = safe(get_weather)
    st = safe(get_standing)
    results = safe(get_results)
    fixtures = safe(get_fixtures)
    leaders = safe(get_leaders)
    england = safe(get_england)
    badge = safe(get_badge)
    news = safe(get_headlines)

    img = Image.new("L", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    y = 36
    y = draw_weather(d, y, wx)
    rule(d, y)
    y = draw_forest(img, d, y + 16, st, results, fixtures, leaders, badge)
    rule(d, y)
    y = draw_england(d, y + 16, england)
    rule(d, y)
    draw_news(d, y + 16, news)
    draw_footer(d, now)
    ok = sum(x is not None for x in (wx, st, results, fixtures, leaders, england, news))
    return img, ok, {"weather": wx is not None, "weather_data": wx}


def render_sleep():
    img = Image.new("L", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    d.text((W // 2, H // 2 - 50), "Good night", font=font(96, bold=True), fill=BLACK, anchor="mm")
    d.text((W // 2, H // 2 + 50), "Dashboard resumes at 06:30", font=font(36), fill=DARK, anchor="mm")
    d.rectangle([W // 2 - 120, H // 2 + 110, W // 2 + 120, H // 2 + 113], fill=BLACK)
    return img


def save(img, path):
    assert img.mode == "L" and img.size == (W, H)
    img.save(path, format="PNG", optimize=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="public")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    now = datetime.now(UK)
    dash, ok, flags = render_dashboard(now)
    if ok == 0:
        print("ERROR: every data source failed; not publishing", file=sys.stderr)
        return 1
    if not flags["weather"]:
        print("ERROR: no live or cached weather; not publishing", file=sys.stderr)
        return 1
    save(dash, os.path.join(args.out, "dashboard.png"))
    save(render_sleep(), os.path.join(args.out, "sleep.png"))
    wx = flags.get("weather_data")
    if wx and wx.get("raw"):
        with open(os.path.join(args.out, "weather.json"), "w") as fh:
            json.dump({
                "as_of": wx["as_of"].isoformat() if wx.get("as_of") else None,
                "stale": bool(wx.get("stale")),
                "raw": wx["raw"],
            }, fh)
    with open(os.path.join(args.out, "index.html"), "w") as fh:
        fh.write('<!doctype html><title>Kindle dashboard</title>'
                 '<p>Updated %s</p><img src="dashboard.png" width="536"> <img src="sleep.png" width="536">'
                 % now.strftime("%Y-%m-%d %H:%M %Z"))
    print("Rendered %d/7 sources at %s" % (ok, now.strftime("%H:%M %Z")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
