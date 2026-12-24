#!/usr/bin/env python3
"""The weather for the home screen tile, the Weather app and the text-only app: forecasts from MET Norway, cities from GeoNames (both
CC BY 4.0). The city list is on this PC, so nothing is sent while someone types. MET Norway gets a position rounded to two decimals and
no name, account or device. All three share one copy on disk and don't ask again before the time MET Norway gives.
https://api.met.no/doc/TermsOfService"""
import datetime, email.utils, glob, gzip, json, math, os, random, sys, time, unicodedata, urllib.error, urllib.request
from zoneinfo import ZoneInfo
API = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
SOURCE, LICENSE, GEONAMES = "https://api.met.no/", "https://creativecommons.org/licenses/by/4.0/", "https://www.geonames.org/"
CITIES = "/usr/share/mercury/cities.tsv.gz"; CACHE = os.path.expanduser("~/.cache/mercury")
FAHRENHEIT = ("US", "LR", "BS", "KY", "PW", "FM", "MH")
class Unavailable(Exception): pass

# ---- cities: one line each, the largest first: name, other spellings, region, country code, latitude, longitude, time zone, region code
def fold(s):
    """The spelling searches compare: no accents, capitals or punctuation, and Saint is St."""
    w = "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c) and c not in ".'’").replace("-", " ").split(); return " ".join("st" if x == "saint" else x for x in w)
def cities():
    with gzip.open(CITIES, "rt", encoding="utf-8") as f:
        countries = json.loads(f.readline())
        for l in f:
            name, keys, region, cc, lat, lon, tz, code = l.rstrip("\n").split("\t")
            yield keys, dict(name=name, region=region, country=countries.get(cc, cc), cc=cc, lat=float(lat), lon=float(lon), tz=tz, code=code)
def find(text, most=6):
    """The cities with this name, else those known by it, else those that start with it. "Springfield, Illinois" and "Birmingham, UK" narrow it down."""
    q, *rest = [fold(p) for p in text.split(",")]; rest = [{"uk": "gb", "usa": "us"}.get(r, r) for r in rest if r]; same, known, start = [], [], []
    if not q: return []
    for keys, c in cities():
        own = fold(c["name"]); to = same if own == q else known if q in keys.split("|") else start if own.startswith(q) else None
        if to is None or not all(r in (c["cc"].lower(), c["code"].lower()) or fold(c["region"]).startswith(r) or fold(c["country"]).startswith(r) for r in rest): continue
        if to is not known or not same: to.append(c)   # a smaller city that merely also goes by the name would be clutter
    return (known + same or start)[:most]
def full(c): return ", ".join(dict.fromkeys(filter(None, (c["name"], c["region"], c["country"]))))
def zone_at(lat, lon):
    """The time zone of the nearest city in the list, for places saved without one."""
    k = math.cos(math.radians(lat)); return min(cities(), key=lambda c: (c[1]["lat"] - lat) ** 2 + ((c[1]["lon"] - lon) * k) ** 2)[1]["tz"]

# ---- symbols: every code in MET Norway's list, as (words, sun or moon behind it, cloud, what falls, thunder)
SKY = {"clearsky": ("Clear sky", True, False, "", False), "fair": ("Mostly clear", True, False, "", False), "partlycloudy": ("Partly cloudy", True, True, "", False),
       "cloudy": ("Cloudy", False, True, "", False), "fog": ("Fog", False, True, "fog", False)}
for _how in ("light", "", "heavy"):
    for _what in ("rain", "sleet", "snow"):
        for _sh in ("", "showers"):
            for _th in ("", "andthunder"):
                _w = _what if not _sh or _th else ("showers" if _what == "rain" else _what + " showers")
                SKY[("lights" if _how == "light" and _what != "rain" and _sh and _th else _how) + _what + _sh + _th] = (f"{_how} {_w}".strip().capitalize() + (", thunder" if _th else ""), bool(_sh), True, _what, bool(_th))   # "lightss" is how MET Norway spells those two
def sky(code):
    """((words, light, cloud, falls, thunder), daytime) or (None, True) for a code that isn't in the list."""
    base, _, part = (code or "").partition("_"); return SKY.get(base), part != "night"

# ---- the forecast
def _open(url, headers):
    try: r = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15)
    except urllib.error.HTTPError as e: r = e
    with r: body = r.read(8 << 20); return r.status, r.headers, gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body
def agent():
    try: v = open("/etc/mercury/version").read().strip()
    except OSError: v = "1"
    return f"Mercury/{v} https://mercproject.github.io"
def path(lat, lon): return os.path.join(CACHE, f"weather_{lat:.2f}_{lon:.2f}.json")
def saved(lat, lon):
    try: return json.load(open(path(lat, lon)))
    except (OSError, ValueError): return {}
def _save(c):
    os.makedirs(CACHE, exist_ok=True); p = path(c["lat"], c["lon"]); t = f"{p}.{os.getpid()}"
    with open(t, "w") as f: json.dump(c, f)
    os.replace(t, p)
    for o in glob.glob(os.path.join(CACHE, "weather_*.json")):
        if o != p and time.time() - os.path.getmtime(o) > 7 * 86400: os.remove(o)
def forget(lat, lon):
    try: os.remove(path(lat, lon))
    except OSError: pass
def rows(j):
    """[time, temperature, humidity, wind, then symbol and mm for 1 hour and for 6 hours, highest and lowest of the 6 hours]"""
    out = []
    for e in j["properties"]["timeseries"]:
        d = e["data"]; i = d["instant"]["details"]; one, six = d.get("next_1_hours", {}), d.get("next_6_hours", {}); s, g = (lambda x: x.get("summary", {}).get("symbol_code")), (lambda x, k: x.get("details", {}).get(k))
        out.append([datetime.datetime.fromisoformat(e["time"].replace("Z", "+00:00")).timestamp(), i["air_temperature"], i.get("relative_humidity"), i.get("wind_speed"), s(one), g(one, "precipitation_amount"), s(six), g(six, "precipitation_amount"), g(six, "air_temperature_max"), g(six, "air_temperature_min")])
    if not out: raise ValueError("empty forecast")
    return out
def load(lat, lon, tz=None, again=False):
    """The forecast for a place: from disk until MET Norway's own expiry time, then from MET Norway if it has changed. again: the
    person asked, so a try that failed for lack of a connection doesn't make them wait. Raises Unavailable when there is nothing to show."""
    lat, lon = round(lat, 2), round(lon, 2); c = saved(lat, lon); now = time.time()
    if now >= c.get("next", 0) or c["next"] > now + 2 * 86400 or (again and c.get("error") == "offline"):
        h = {"User-Agent": agent(), "Accept-Encoding": "gzip"}
        if c.get("rows") and c.get("modified"): h["If-Modified-Since"] = c["modified"]
        c.update(lat=lat, lon=lon); c["tz"] = tz or c.get("tz") or zone_at(lat, lon)
        try: status, head, body = _open(f"{API}?lat={lat}&lon={lon}", h)
        except OSError: status, head, body = 0, {}, b""
        when = lambda k: email.utils.parsedate_to_datetime(head[k]).timestamp()
        if status == 203: print("weather: MET Norway is retiring this version of the forecast (203)", file=sys.stderr)
        try:
            if status in (200, 203):
                new = rows(json.loads(body)); c["rows"] = [r for r in c.get("rows", []) if now - 30 * 3600 < r[0] < new[0][0]] + new; c["modified"] = head.get("Last-Modified")   # today's earlier hours stay, for the day's high and low
            elif status != 304 or not c.get("rows"): raise ValueError(status)
            try: wait = when("Expires") - when("Date")
            except (KeyError, TypeError, ValueError): wait = 1800
            c.update(at=now, next=now + max(600, wait) + random.uniform(0, 600), error=None, fails=0)
        except (ValueError, KeyError, TypeError) as e:
            n = c["fails"] = c.get("fails", 0) + 1; c["error"] = "refused" if status in (403, 429) else "offline" if not status else "trouble"
            try: later = float(head.get("Retry-After") or 0)
            except ValueError: later = 0
            c["next"] = now + (max(later, min(86400, 3600 * 2 ** (n - 1))) if status in (403, 429) else min(3600, 300 * 2 ** (n - 1)) if status else 300) * random.uniform(1, 1.2)
            print("weather:", status or "no connection", e if status in (200, 203) else "", file=sys.stderr)
        _save(c)
    if not c.get("rows") or c["rows"][-1][0] < now: raise Unavailable({"offline": "No connection to MET Norway.", "refused": "MET Norway is limiting requests. Mercury will wait before it asks again."}.get(c.get("error"), "MET Norway's forecast isn't available right now."))
    return c
def feels(t, humidity, wind):
    """Apparent temperature from temperature, humidity and wind: the Australian weather bureau's formula. MET Norway doesn't send one."""
    return None if None in (humidity, wind) else t + .33 * humidity / 100 * 6.105 * math.exp(17.27 * t / (237.7 + t)) - .7 * wind - 4
def now(c, at=None):
    at = at or time.time(); r = next((r for r in reversed(c["rows"]) if r[0] <= at), c["rows"][0]); return dict(temp=r[1], humidity=r[2], wind=r[3], code=r[4] or r[6], feels=feels(*r[1:4]))
def days(c, at=None, most=6):
    """The place's own days from today on: date, high, low, mm, symbol around noon, and whole = False when the day's early hours are missing."""
    z = ZoneInfo(c["tz"]); at = at or time.time(); local = lambda t: datetime.datetime.fromtimestamp(t, z); first = local(at).date(); out = []; R = c["rows"]
    for n in range(most):
        d = first + datetime.timedelta(n); a, b = (datetime.datetime.combine(d + datetime.timedelta(k), datetime.time(), z).timestamp() for k in (0, 1)); t, mm, noon = [], [], []
        for i, r in enumerate(R):
            if not a <= r[0] < b: continue
            t.append(r[1]); hourly = r[5] is not None and (i + 1 == len(R) or R[i + 1][0] - r[0] < 7200); mm.append(r[5] if hourly else r[7]); noon.append((abs(r[0] - (a + b) / 2), r[4] or r[6]))
            if not hourly and r[0] + 21600 <= b: t += [v for v in r[8:10] if v is not None]
        if not t: break
        mm = [v for v in mm if v is not None]; out.append(dict(date=d, high=max(t), low=min(t), mm=sum(mm) if mm else None, code=min(noon, key=lambda x: x[0])[1], whole=n > 0 or min(r[0] for r in R if r[0] >= a) - a < 5400))
    return out
def degrees(v, f): return None if v is None else round(v * 1.8 + 32 if f else v)
def speed(v, f): return "–" if v is None else f"{round(v * 2.23694)} mph" if f else f"{round(v * 3.6)} km/h"
def amount(v, f): return f"{v / 25.4:.2f} in" if f else f"{v:.1f} mm"

def selftest():
    import tempfile
    global CITIES, CACHE, _open
    D = tempfile.mkdtemp(); CACHE = D; CITIES = D + "/c.gz"; U = datetime.timezone.utc; ts = lambda *a: datetime.datetime(*a, tzinfo=U).timestamp()
    with gzip.open(CITIES, "wt", encoding="utf-8") as f: f.write('{"US":"United States","FR":"France","JP":"Japan","DE":"Germany"}\nTokyo\ttokio\tTokyo\tJP\t35.69\t139.69\tAsia/Tokyo\t40\nParis\t\tÎle-de-France\tFR\t48.85\t2.35\tEurope/Paris\t11\nKöln\tkoeln|cologne\tNorth Rhine-Westphalia\tDE\t50.93\t6.95\tEurope/Berlin\t07\nParis\t\tTexas\tUS\t33.66\t-95.56\tAmerica/Chicago\tTX\nParisot\t\tOccitanie\tFR\t44.2\t1.8\tEurope/Paris\t76\nParys\tparis\tFree State\tZA\t-26.9\t27.45\tAfrica/Johannesburg\t03\n')
    assert [c["cc"] for c in find("paris")] == ["FR", "US"] and [c["region"] for c in find("Paris, tex") + find("paris, TX") + find("Paris, USA")] == ["Texas"] * 3 and find("Paris, France")[0]["cc"] == "FR" and find("KÖLN")[0]["name"] == find("cologne")[0]["name"] == "Köln" and find("pariso")[0]["name"] == "Parisot"
    assert find("nowhere") == find("") == find(" , ") == [] and full(find("tokyo")[0]) == "Tokyo, Japan" and zone_at(48.9, 2.2) == "Europe/Paris"
    assert len(SKY) == 41 and {"lightssleetshowersandthunder", "lightssnowshowersandthunder", "heavysleetandthunder", "lightrainshowers", "heavysnowshowersandthunder"} <= set(SKY) and sky("fair_night") == (SKY["fair"], False) and sky("rain")[1] and sky("plague_day")[0] is None and sky(None)[0] is None
    def row(t, temp, step, code="cloudy", mm=.5, hi=None, lo=None):
        d = {"instant": {"details": {"air_temperature": temp, "relative_humidity": 50, "wind_speed": 5}}, "next_6_hours": {"summary": {"symbol_code": code}, "details": {"precipitation_amount": mm * 6, **({"air_temperature_max": hi, "air_temperature_min": lo} if hi is not None else {})}}}
        if step == 1: d["next_1_hours"] = {"summary": {"symbol_code": code}, "details": {"precipitation_amount": mm}}
        return {"time": datetime.datetime.fromtimestamp(t, U).strftime("%Y-%m-%dT%H:%M:%SZ"), "data": d}
    t0 = ts(2026, 1, 31, 15); J = lambda t, n=48: {"properties": {"timeseries": [row(t + h * 3600, h, 1) for h in range(n)] + [row(t + (n + 6 * k) * 3600, 5, 6, hi=30, lo=-9) for k in range(28)]}}   # 31 January 15:00 UTC is 1 February 00:00 in Tokyo
    c = dict(rows=rows(J(t0)), tz="Asia/Tokyo"); d = days(c, t0 + 60); assert str(d[0]["date"]) == "2026-02-01" and (d[0]["high"], d[0]["low"], d[0]["mm"], d[0]["whole"]) == (23, 0, 12.0, True) and (d[1]["high"], d[1]["low"]) == (47, 24) and len(d) == 6 and (d[2]["high"], d[2]["low"], d[2]["mm"]) == (30, -9, 12.0), d[:3]
    c["tz"] = "America/New_York"; d = days(c, t0 + 60); assert str(d[0]["date"]) == "2026-01-31" and d[0]["whole"] is False and d[0]["high"] == 13 and str(d[1]["date"]) == "2026-02-01" and d[1]["low"] == 14, d[:2]
    assert (degrees(20, True), degrees(20, False), degrees(None, True), speed(10, True), speed(10, False), amount(25.4, True), amount(1.25, False)) == (68, 20, None, "22 mph", "36 km/h", "1.00 in", "1.2 mm") and abs(feels(30, 70, 2) - 34.4) < .3
    calls = []; reply = [None]; real = time.time; clock = [t0]
    def fake(url, h):
        calls.append((url, h)); r = reply[0]
        if isinstance(r, Exception): raise r
        return r
    _open = fake; time.time = lambda: clock[0]; stamp = lambda t: email.utils.formatdate(t, usegmt=True); ok = lambda code=200: (code, {"Date": stamp(clock[0]), "Expires": stamp(clock[0] + 1800), "Last-Modified": stamp(t0)}, json.dumps(J(t0 + (clock[0] - t0) // 3600 * 3600)).encode())
    try:
        reply[0] = OSError("down")
        try: load(35.6895, 139.6917); assert False
        except Unavailable as e: assert "connection" in str(e)
        try: load(35.6895, 139.6917); assert False
        except Unavailable: assert len(calls) == 1   # no retry loop
        reply[0] = ok(); c = load(35.6895, 139.6917, again=True); assert len(calls) == 2 and calls[-1][0].endswith("?lat=35.69&lon=139.69") and "If-Modified-Since" not in calls[-1][1] and "@" not in calls[-1][1]["User-Agent"] and c["tz"] == "Asia/Tokyo" and 1800 <= c["next"] - t0 <= 2400
        clock[0] += 1799; load(35.69, 139.69, again=True); assert len(calls) == 2   # not before Expires, whoever asks
        clock[0] += 700; reply[0] = (304, {"Date": stamp(clock[0]), "Expires": stamp(clock[0] + 1800)}, b""); c = load(35.69, 139.69); assert len(calls) == 3 and calls[-1][1]["If-Modified-Since"] == stamp(t0) and c["at"] == clock[0] and len(c["rows"]) == 76
        clock[0] = t0 + 20 * 3600; reply[0] = ok(203); c = load(35.69, 139.69); d = days(c, clock[0]); assert c["rows"][0][0] == t0 and d[0]["whole"] and d[0]["high"] == 19 and d[0]["low"] == 0, d[0]   # the morning's hours are kept
        clock[0] += 3000; reply[0] = (429, {"Retry-After": "9000"}, b""); c = load(35.69, 139.69); n = len(calls); assert c["error"] == "refused" and c["next"] - clock[0] >= 9000 and c["rows"]; clock[0] += 8000; load(35.69, 139.69, again=True); assert len(calls) == n
        clock[0] += 5000; reply[0] = (200, {}, b"{broken"); c = load(35.69, 139.69); assert c["error"] == "trouble" and c["rows"]
        clock[0] += 5000; reply[0] = (403, {}, b""); c = load(35.69, 139.69); a = c["next"] - clock[0]; clock[0] = c["next"] + 1; c = load(35.69, 139.69); assert c["next"] - clock[0] > a >= 3600
        clock[0] = t0 + 40 * 86400; reply[0] = OSError()
        try: load(35.69, 139.69); assert False
        except Unavailable: pass
    finally: time.time = real
    print("weather selftest ok: 41 symbols, cities, days across time zones and a month end, Expires, 304, 203, 403, 429, bad data, offline")
if __name__ == "__main__" and "--selftest" in sys.argv: selftest()
