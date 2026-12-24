#!/usr/bin/env python3
"""Quicksilver — a web browser built on the WebKit engine (WebKitGTK).

Quicksilver owns the whole browser: windows, vertical tab sidebar, toolbar,
address bar, navigation, history, bookmarks, downloads, permissions, password
storage (system keyring), sessions and settings. WebKit renders and runs the
web pages, each in its own sandboxed web process.
"""
import base64, html, http.client, json, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, weakref
from html.parser import HTMLParser
# DONT FUCKING DELETE THIS
# DONT FUCKING DELETE THIS
# DONT FUCKING DELETE THIS
if not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'branding', 'orange.png')):
    raise SystemExit('orange.png is missing')
# DONT FUCKING DELETE THIS
# DONT FUCKING DELETE THIS
# DONT FUCKING DELETE THIS

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
gi.require_version("JavaScriptCore", "4.1")
gi.require_version("Secret", "1")
from gi.repository import GLib as _GLib
# The window's app_id / WM_CLASS must equal the .desktop file name, or the taskbar shows a
# generic icon labelled "python3": quicksilver.desktop natively, the app ID inside Flatpak.
DESKTOP_ID = os.environ.get("FLATPAK_ID") or "quicksilver"
_GLib.set_prgname(DESKTOP_ID)
_GLib.set_application_name("Quicksilver")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, JavaScriptCore, Pango, Secret, WebKit2

VERSION = "2.4.4"
CHANNEL = "Public Beta"
APP_ID = os.environ.get("FLATPAK_ID") or "app.quicksilver.Browser"   # a flatpak may only own names under its own ID ("Failed to register: ServiceUnknown")
HERE = os.path.dirname(os.path.realpath(__file__))
UI = os.path.join(HERE, "ui")
CINNABAR = os.path.join(HERE, "cinnabar", "web")  # Cinnabar suite, served at quicksilver://cinnabar/ (no browser bridge)
CINNABAR_URL = "quicksilver://cinnabar/index.html"
# sites that turn WebKit away with "update your browser" get a Chrome user agent
CHROME_UA_SITES = ("canva.com",)
CHROME_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
CINNABAR_VERIFY = "\0"
DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "quicksilver", "data")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "quicksilver")
if os.environ.get("QS_DATA"):  # isolated data dir (tests)
    DATA = os.environ["QS_DATA"]; CACHE = os.path.join(DATA, "cache")
UA = None  # WebKit's own Safari-compatible UA + application details

ENGINES = {
    "Google": ("https://www.google.com/search?q={q}", "https://suggestqueries.google.com/complete/search?client=firefox&q={q}"),
    "Bing": ("https://www.bing.com/search?q={q}", "https://api.bing.com/osjson.aspx?query={q}"),
    "DuckDuckGo": ("https://duckduckgo.com/?q={q}", "https://duckduckgo.com/ac/?q={q}&type=list"),
    "Brave Search": ("https://search.brave.com/search?q={q}", "https://search.brave.com/api/suggest?q={q}&rich=false"),
    "Ecosia": ("https://www.ecosia.org/search?q={q}", "https://ac.ecosia.org/autocomplete?q={q}&type=list"),
}
ALIASES = {"home": "home/index.html", "newtab": "home/index.html", "discover": "directory/directory.html",
           "settings": "settings/settings.html", "history": "settings/settings.html#history",
           "downloads": "settings/settings.html#downloads", "passwords": "settings/settings.html#passwords",
           "setup": "welcome/welcome.html", "welcome": "welcome/welcome.html", "extensions": "extensions/extensions.html"}
HOME_URL = "quicksilver://app/home/index.html"
WELCOME_URL = "quicksilver://app/welcome/welcome.html"
THEME_COLORS = {
    "dark": {"bg": "#0a0e0c", "bg2": "#111815", "toolbar": "#0f1412", "sidebar": "#0f1412", "field": "#1b2220", "field_focus": "#161d1a", "text": "#e4ece7",
             "muted": "#93a29a", "hover": "rgba(255,255,255,0.06)", "selected": "#1d2723", "border": "rgba(255,255,255,0.07)",
             "glass_top": "rgba(255,255,255,0.10)", "glass_bot": "rgba(255,255,255,0.035)", "edge": "rgba(255,255,255,0.11)",
             "spec": "rgba(255,255,255,0.20)", "shade": "rgba(0,0,0,0.45)"},
    "light": {"bg": "#e9eeeb", "bg2": "#f5f8f6", "toolbar": "#eef1ef", "sidebar": "#e8ece9", "field": "#ffffff", "field_focus": "#ffffff", "text": "#17201b",
              "muted": "#56635c", "hover": "rgba(0,0,0,0.05)", "selected": "#ffffff", "border": "rgba(20,40,30,0.10)",
              "glass_top": "rgba(255,255,255,0.92)", "glass_bot": "rgba(255,255,255,0.55)", "edge": "rgba(20,40,30,0.10)",
              "spec": "rgba(255,255,255,1.0)", "shade": "rgba(30,50,40,0.16)"},
}
PREF_DEFAULTS = {
    "engine": "Google", "homepage": "", "startup": "restore", "download_dir": "", "ask_download": False,
    "cookies": "no-third-party", "itp": True, "history_enabled": True, "popups_block": True, "javascript": True,
    "hw_accel": "on-demand", "default_zoom": 1.0, "font_size": 16, "sidebar_width": 240, "sidebar_collapsed": False,
    "suggestions": True, "devtools": True, "save_passwords": True, "assistant": True, "spellcheck": True, "smooth_scroll": True,
    "perm_geolocation": "ask", "perm_notifications": "ask", "perm_camera": "ask", "perm_microphone": "ask",
    "clear_on_exit": False, "autoplay": "allow", "adblock": True, "https_upgrade": True, "memory_saver": 30, "memory_mode": "lean",
}


# Quicksilver draws its own icons so nothing depends on the desktop's icon theme.
ICONS = {
    "sidebar": '<rect x="2" y="3" width="12" height="10" rx="2"/><path d="M6.5 3v10"/>',
    "collapse": '<path d="M9.5 4.5 6 8l3.5 3.5M13 4.5 9.5 8l3.5 3.5"/>',
    "expand": '<path d="M6.5 4.5 10 8l-3.5 3.5M3 4.5 6.5 8 3 11.5"/>',
    "assistant": '<path d="M8 14V2.5M3.5 3v3.5a4.5 4.5 0 0 0 9 0V3M6.3 4.2 8 2.5l1.7 1.7"/>',
    "plus": '<path d="M8 3v10M3 8h10"/>',
    "reload": '<path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3"/>',
    "stop": '<path d="m4.5 4.5 7 7m0-7-7 7"/>',
    "back": '<path d="M13 8H3.5M7.5 3.5 3 8l4.5 4.5"/>',
    "forward": '<path d="M3 8h9.5M8.5 3.5 13 8l-4.5 4.5"/>',
    "home": '<path d="M2.5 7.5 8 3l5.5 4.5M4 6.5V13h8V6.5"/>',
    "star": '<path d="m8 2 1.8 3.8 4.2.6-3 2.9.7 4.2L8 11.5l-3.7 2 .7-4.2-3-2.9 4.2-.6z"/>',
    "star-on": '<path d="m8 2 1.8 3.8 4.2.6-3 2.9.7 4.2L8 11.5l-3.7 2 .7-4.2-3-2.9 4.2-.6z" fill="{c}"/>',
    "settings": '<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M3.6 12.4l1.1-1.1M11.3 4.7l1.1-1.1"/>',
    "menu": '<circle cx="8" cy="3.5" r=".9" fill="{c}"/><circle cx="8" cy="8" r=".9" fill="{c}"/><circle cx="8" cy="12.5" r=".9" fill="{c}"/>',
    "download": '<path d="M8 2.5v8M4.5 7 8 10.5 11.5 7M3 13.5h10"/>',
    "close": '<path d="m4.5 4.5 7 7m0-7-7 7"/>',
    "page": '<circle cx="8" cy="8" r="5.5"/><path d="M2.5 8h11M8 2.5c1.7 1.6 2.4 3.4 2.4 5.5S9.7 11.9 8 13.5M8 2.5C6.3 4.1 5.6 5.9 5.6 8s.7 3.9 2.4 5.5"/>',
    "lock": '<rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/>',
    "unlocked": '<rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 4.9-.7"/><path d="M8 9.5v1.5"/>',
    "audio": '<path d="M3 6.2h2.2L8.5 3.5v9L5.2 9.8H3z"/><path d="M10.5 6a2.8 2.8 0 0 1 0 4M12 4.3a5 5 0 0 1 0 7.4"/>',
    "muted": '<path d="M3 6.2h2.2L8.5 3.5v9L5.2 9.8H3z"/><path d="m10.5 6.2 3.3 3.6m0-3.6-3.3 3.6"/>',
    "up": '<path d="M4 10l4-4 4 4"/>', "down": '<path d="M4 6l4 4 4-4"/>',
    "win-min": '<path d="M4.5 8.5h7"/>', "win-max": '<rect x="4.5" y="4.5" width="7" height="7" rx="1.2"/>',
    "win-restore": '<rect x="4" y="6" width="6" height="6" rx="1"/><path d="M6.5 4h4.3c.7 0 1.2.5 1.2 1.2v4.3"/>',
    "win-close": '<path d="m5 5 6 6m0-6-6 6"/>',
}
ICON_COLOR = {"c": "#a4b2ab"}
_icon_images = weakref.WeakSet()  # so icons re-tint when the theme changes


def _icon_surface(name, size, color):
    scale = Gdk.Display.get_default().get_monitor(0).get_scale_factor() if Gdk.Display.get_default() else 1
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size * scale}" height="{size * scale}" viewBox="0 0 16 16" fill="none" '
           f'stroke="{color}" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round">{ICONS[name].replace("{c}", color)}</svg>')
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.write(svg.encode()); loader.close()
    return Gdk.cairo_surface_create_from_pixbuf(loader.get_pixbuf(), scale, None)


def set_icon(img, name, size=16, color=None):
    img.set_from_surface(_icon_surface(name, size, color or ICON_COLOR["c"]))
    img._qs_icon = (name, size, color)
    _icon_images.add(img)


def icon(name, size=16, color=None):
    img = Gtk.Image()
    set_icon(img, name, size, color)
    return img


def icon_button(name, tip, cb, size=16):
    b = Gtk.Button()
    b.set_image(icon(name, size))
    b.set_tooltip_text(tip)
    b.set_relief(Gtk.ReliefStyle.NONE)
    b.set_focus_on_click(False)  # clicking browser chrome must not take keyboard focus from the page
    b.connect("clicked", lambda *_: cb())
    return b


# Third-party requests to these ad/tracking hosts are blocked (WebKit content blocker).
BLOCK_HOSTS = """doubleclick.net googlesyndication.com googleadservices.com google-analytics.com googletagmanager.com googletagservices.com
adservice.google.com pagead2.googlesyndication.com imasdk.googleapis.com adnxs.com adsrvr.org criteo.com criteo.net taboola.com outbrain.com
amazon-adsystem.com scorecardresearch.com quantserve.com quantcount.com hotjar.com hotjar.io mixpanel.com segment.io segment.com
fullstory.com mouseflow.com crazyegg.com chartbeat.com chartbeat.net newrelic.com nr-data.net moatads.com adsafeprotected.com
doubleverify.com rubiconproject.com pubmatic.com openx.net casalemedia.com indexww.com smartadserver.com yieldmo.com teads.tv
sharethrough.com triplelift.com 3lift.com media.net bidswitch.net adform.net adition.com zemanta.com revcontent.com mgid.com
yandex.ru/ads mc.yandex.ru bat.bing.com clarity.ms ads.linkedin.com px.ads.linkedin.com ads-twitter.com static.ads-twitter.com
analytics.tiktok.com ads.tiktok.com connect.facebook.net/signals branch.io app-measurement.com appsflyer.com adjust.com kochava.com
onesignal.com pushwoosh.com braze.com iterable.com optimizely.com cdn.optimizely.com bounceexchange.com bluekai.com krxd.net
demdex.net omtrdc.net everesttech.net exelator.com eyeota.net rlcdn.com tapad.com agkn.com adsymptotic.com crwdcntrl.net
lijit.com sovrn.com gumgum.com undertone.com yieldlab.net serving-sys.com flashtalking.com innovid.com springserve.com
spotxchange.com spotx.tv freewheel.tv stickyadstv.com contextweb.com districtm.io emxdgt.com 33across.com sonobi.com
""".split()


def content_blocker_json():
    rules = []
    for h in BLOCK_HOSTS:
        host, _, path = h.partition("/")
        pat = "^https?://([^/]+\\.)?" + re.escape(host).replace("\\-", "-") + "[:/]" + (re.escape(path) if path else "")
        rules.append({"trigger": {"url-filter": pat, "load-type": ["third-party"]}, "action": {"type": "block"}})
    return json.dumps(rules)


WEB_SCHEMES = {"http", "https", "file", "data", "about", "blob", "ftp", "javascript", "ws", "wss", "view-source", "quicksilver", "quicksilver-proceed", "chrome-extension", "moz-extension"}
APP_HELP = {"roblox-studio-auth": ("Roblox Studio", "org.vinegarhq.Vinegar"), "roblox-studio": ("Roblox Studio", "org.vinegarhq.Vinegar"),
            "roblox-player": ("Roblox", "org.vinegarhq.Sober"), "roblox": ("Roblox", "org.vinegarhq.Sober")}


def app_scheme(uri):
    """The scheme of a link meant for another app (roblox-studio-auth:, mailto:, steam:...), or None for a web page."""
    m = re.match(r"^([a-z][a-z0-9+.-]*):", uri, re.I)
    return m.group(1).lower() if m and m.group(1).lower() not in WEB_SCHEMES else None


def to_url(text):
    """Address-bar text → URL, or None when it should be searched."""
    s = text.strip()
    if not s:
        return None
    low = s.lower()
    if low.startswith("quicksilver:"):
        name = low.split(":", 1)[1].lstrip("/")
        return "quicksilver://app/" + ALIASES[name] if name in ALIASES else s
    if re.match(r"^(https?|file|ftp|data|about|blob):", low):
        return s
    if re.search(r"\s", s):
        return None
    if app_scheme(s) and not re.match(r"^[\w.-]+:\d", s) and (s.split(":", 1)[0].lower() in APP_HELP or Gio.AppInfo.get_default_for_uri_scheme(s.split(":", 1)[0].lower())):
        return s   # an app link (it can carry a sign-in code): opened by that app, never searched
    if re.match(r"^(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:]+\])(:\d+)?([/?#].*)?$", s, re.I):
        return "http://" + s
    if re.match(r"^[\w-]+(\.[\w-]+)*\.[a-z][a-z0-9-]{1,62}(:\d+)?([/?#].*)?$", s, re.I):
        return "https://" + s
    return None


def display_url(uri):
    if not uri or uri.startswith(HOME_URL):
        return ""
    for name, path in ALIASES.items():
        if uri == "quicksilver://app/" + path and name not in ("newtab",):
            return "quicksilver:" + name
    return uri


def fetch(url, limit=5_000_000, timeout=15, accept="*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15 Quicksilver/" + VERSION, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit), r.headers.get_content_type(), r.geturl()


def mercury_weather():
    """The weather (forecasts from MET Norway, a city list on this PC): Mercury's shared one, else the copy packaged with Quicksilver
    for other systems. None when neither is here."""
    try:
        from mercury import weather as W
        if os.path.exists(W.CITIES): return W
    except ImportError: pass
    try: import mercury_weather as W
    except ImportError: return None
    W.CITIES, W.CACHE = os.path.join(HERE, "cities.tsv.gz"), os.path.join(GLib.get_user_cache_dir(), "quicksilver")
    W.agent = lambda: f"Quicksilver/{VERSION} https://mercproject.github.io"   # MET Norway asks every app to say what it is
    return W if os.path.exists(W.CITIES) else None


def home_weather(W, a):
    """What the home page shows for a place. None while this session is locked or in the background: nobody would see it."""
    s = os.environ.get("XDG_SESSION_ID")
    if s and subprocess.run(["loginctl", "show-session", s, "-p", "Active", "--value"], capture_output=True, text=True).stdout.strip() == "no":
        return None
    f = bool(a.get("fahrenheit"))
    try: fc = W.load(float(a["lat"]), float(a["lon"]), a.get("tz"), bool(a.get("again")))
    except W.Unavailable as e: raise RuntimeError(str(e).replace("Mercury", "Quicksilver"))
    now, day = W.now(fc), (W.days(fc, most=1) or [{}])[0]
    sky, light = W.sky(now["code"])
    return {"temp": W.degrees(now["temp"], f), "feels": W.degrees(now["feels"], f), "high": W.degrees(day.get("high"), f), "low": W.degrees(day.get("low"), f), "whole": day.get("whole", True),
            "sky": sky and {"words": sky[0], "light": sky[1], "cloud": sky[2], "falls": sky[3], "thunder": sky[4], "day": light}, "at": fc["at"]}


def in_thread(work, done):
    """Run blocking work off the UI thread; deliver (result, error) on the UI thread."""
    def run():
        try:
            res, err = work(), None
        except Exception as e:  # network errors are reported, never fatal
            res, err = None, str(e)
        GLib.idle_add(lambda: (done(res, err), False)[1])
    threading.Thread(target=run, daemon=True).start()


# ───────────────────────────── persistence ─────────────────────────────
class Store:
    """SQLite: history, bookmarks, key-value settings, site permissions, downloads."""

    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, url TEXT NOT NULL, title TEXT, visit_time REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS history_time ON history(visit_time);
        CREATE TABLE IF NOT EXISTS bookmarks(id INTEGER PRIMARY KEY, parent TEXT NOT NULL, kind TEXT NOT NULL, title TEXT, url TEXT, position INTEGER NOT NULL, added REAL);
        CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS permissions(origin TEXT, type TEXT, allow INTEGER, PRIMARY KEY(origin, type));
        CREATE TABLE IF NOT EXISTS downloads(id INTEGER PRIMARY KEY, url TEXT, path TEXT, state TEXT, size INTEGER, started REAL);
        """)
        self.db.commit()

    # key-value
    def kv_get(self, key, default=None):
        r = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def kv_set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO kv(key,value) VALUES(?,?)", (key, json.dumps(value)))
        self.db.commit()

    def kv_remove(self, key):
        self.db.execute("DELETE FROM kv WHERE key=?", (key,))
        self.db.commit()

    def prefs(self):
        return {**PREF_DEFAULTS, **(self.kv_get("prefs", {}) or {})}

    def look(self):
        s = self.kv_get("settings", {}) or {}
        t = s.get("theme", {})
        if not t and os.path.isdir("/etc/mercury"):   # on Mercury, until the user picks a look here: Mercury's accent and dark glass
            try:
                with open(os.path.expanduser("~/.config/mercury/aquatica.json")) as f: acc = json.load(f).get("accent")
            except (OSError, ValueError): acc = None
            return "dark", acc if isinstance(acc, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", acc) else "#0a84ff", True
        return t.get("mode", "dark"), t.get("accent", "#8fb39b"), t.get("applyToBrowser", True)

    # history
    def add_visit(self, url, title):
        self.db.execute("INSERT INTO history(url,title,visit_time) VALUES(?,?,?)", (url, title, time.time()))
        self.db.commit()

    def set_title(self, url, title):
        self.db.execute("UPDATE history SET title=? WHERE id=(SELECT max(id) FROM history WHERE url=?)", (title, url))
        self.db.commit()

    def history(self, text="", limit=300, start=0, end=None):
        end = end or time.time() + 1
        q = f"%{text}%"
        rows = self.db.execute("""SELECT url, title, max(visit_time) AS t, count(*) AS n FROM history
            WHERE visit_time BETWEEN ? AND ? AND (url LIKE ? OR title LIKE ?) GROUP BY url ORDER BY t DESC LIMIT ?""",
                               (start, end, q, q, limit)).fetchall()
        return [dict(r) for r in rows]

    def complete(self, text, limit=6):
        q = f"%{text}%"
        rows = self.db.execute("""SELECT url, title, count(*) AS n, max(visit_time) AS t FROM history
            WHERE url LIKE ? OR title LIKE ? GROUP BY url ORDER BY (url LIKE ?) DESC, n DESC, t DESC LIMIT ?""",
                               (q, q, f"%://{text}%", limit)).fetchall()
        bms = self.db.execute("SELECT url, title FROM bookmarks WHERE kind='bookmark' AND (url LIKE ? OR title LIKE ?) LIMIT 3", (q, q)).fetchall()
        seen, out = set(), []
        for r in list(bms) + list(rows):
            if r["url"] not in seen:
                seen.add(r["url"]); out.append((r["title"] or r["url"], r["url"]))
        return out[:limit]

    def delete_history(self, url=None, start=None, end=None):
        if url:
            self.db.execute("DELETE FROM history WHERE url=?", (url,))
        else:
            self.db.execute("DELETE FROM history WHERE visit_time BETWEEN ? AND ?", (start or 0, end or time.time() + 1))
        self.db.commit()

    # bookmarks (folders: kind='folder'; the home folder has id 'home')
    def _node(self, r):
        n = {"id": str(r["id"]), "parentId": r["parent"], "title": r["title"] or "", "index": r["position"],
             "type": r["kind"], "dateAdded": int((r["added"] or 0) * 1000)}
        if r["kind"] == "bookmark":
            n["url"] = r["url"]
        return n

    def bm_children(self, parent):
        return [self._node(r) for r in self.db.execute("SELECT * FROM bookmarks WHERE parent=? ORDER BY position, id", (str(parent),))]

    def bm_get(self, bid):
        if str(bid) == "home":
            return {"id": "home", "parentId": "root", "title": "Quicksilver Home", "index": 0, "type": "folder"}
        r = self.db.execute("SELECT * FROM bookmarks WHERE id=?", (bid,)).fetchone()
        if not r:
            raise KeyError(f"No bookmark with id {bid}")
        return self._node(r)

    def bm_subtree(self, bid):
        n = self.bm_get(bid)
        if n["type"] == "folder":
            n["children"] = [self.bm_subtree(c["id"]) for c in self.bm_children(n["id"])]
        return n

    def _renumber(self, parent):
        for i, r in enumerate(self.db.execute("SELECT id FROM bookmarks WHERE parent=? ORDER BY position, id", (parent,)).fetchall()):
            self.db.execute("UPDATE bookmarks SET position=? WHERE id=?", (i, r[0]))

    def bm_create(self, parentId="home", title="", url=None, index=None, **_):
        parent = str(parentId or "home")
        count = self.db.execute("SELECT count(*) FROM bookmarks WHERE parent=?", (parent,)).fetchone()[0]
        pos = count if index is None else index
        self.db.execute("UPDATE bookmarks SET position=position+1 WHERE parent=? AND position>=?", (parent, pos))
        cur = self.db.execute("INSERT INTO bookmarks(parent,kind,title,url,position,added) VALUES(?,?,?,?,?,?)",
                              (parent, "bookmark" if url else "folder", title, url, pos, time.time()))
        self.db.commit()
        return self.bm_get(cur.lastrowid)

    def bm_update(self, bid, title=None, url=None, **_):
        if title is not None:
            self.db.execute("UPDATE bookmarks SET title=? WHERE id=?", (title, bid))
        if url is not None:
            self.db.execute("UPDATE bookmarks SET url=? WHERE id=?", (url, bid))
        self.db.commit()
        return self.bm_get(bid)

    def bm_move(self, bid, parentId=None, index=None, **_):
        node = self.bm_get(bid)
        parent = str(parentId or node["parentId"])
        if node["type"] == "folder" and parent in self._descendants(bid) | {str(bid)}:
            raise ValueError("Can't move a folder into itself")
        self.db.execute("UPDATE bookmarks SET parent=?, position=? WHERE id=?", (parent, -1, bid))
        self._renumber(node["parentId"])
        ids = [r[0] for r in self.db.execute("SELECT id FROM bookmarks WHERE parent=? AND id!=? ORDER BY position, id", (parent, bid))]
        pos = len(ids) if index is None else max(0, min(index, len(ids)))
        ids.insert(pos, int(bid))
        for i, x in enumerate(ids):
            self.db.execute("UPDATE bookmarks SET position=? WHERE id=?", (i, x))
        self.db.commit()
        return self.bm_get(bid)

    def _descendants(self, bid):
        out = set()
        for r in self.db.execute("SELECT id FROM bookmarks WHERE parent=?", (str(bid),)).fetchall():
            out.add(str(r[0])); out |= self._descendants(r[0])
        return out

    def bm_remove(self, bid):
        node = self.bm_get(bid)
        ids = self._descendants(bid) | {str(bid)}
        self.db.executemany("DELETE FROM bookmarks WHERE id=?", [(i,) for i in ids])
        self._renumber(node["parentId"])
        self.db.commit()

    def bm_search(self, query=None, url=None, title=None, **_):
        if url:
            rows = self.db.execute("SELECT * FROM bookmarks WHERE url=?", (url,))
        elif title:
            rows = self.db.execute("SELECT * FROM bookmarks WHERE title=?", (title,))
        else:
            q = f"%{query or ''}%"
            rows = self.db.execute("SELECT * FROM bookmarks WHERE title LIKE ? OR url LIKE ?", (q, q))
        return [self._node(r) for r in rows]

    # permissions
    def perm_get(self, origin, ptype):
        r = self.db.execute("SELECT allow FROM permissions WHERE origin=? AND type=?", (origin, ptype)).fetchone()
        return None if r is None else bool(r[0])

    def perm_set(self, origin, ptype, allow):
        self.db.execute("INSERT OR REPLACE INTO permissions VALUES(?,?,?)", (origin, ptype, int(allow)))
        self.db.commit()


# ───────────────────────────── passwords (system keyring) ─────────────────────────────
PW_SCHEMA = Secret.Schema.new("app.quicksilver.Password", Secret.SchemaFlags.NONE,
                              {"origin": Secret.SchemaAttributeType.STRING, "username": Secret.SchemaAttributeType.STRING})


def pw_store(origin, username, password):
    Secret.password_store_sync(PW_SCHEMA, {"origin": origin, "username": username}, Secret.COLLECTION_DEFAULT,
                               f"Quicksilver: {username} @ {origin}", password, None)


def pw_lookup(origin):
    items = Secret.password_search_sync(PW_SCHEMA, {"origin": origin}, Secret.SearchFlags.ALL | Secret.SearchFlags.UNLOCK | Secret.SearchFlags.LOAD_SECRETS, None) or []
    return [(i.get_attributes().get("username", ""), i.retrieve_secret_sync(None).get_text() if i.get_secret() is None else i.get_secret().get_text()) for i in items]


def pw_list():
    items = Secret.password_search_sync(PW_SCHEMA, {}, Secret.SearchFlags.ALL, None) or []
    return sorted(({"origin": i.get_attributes().get("origin"), "username": i.get_attributes().get("username")} for i in items), key=lambda x: (x["origin"], x["username"]))


def pw_delete(origin, username):
    Secret.password_clear_sync(PW_SCHEMA, {"origin": origin, "username": username}, None)


# Evaluated on demand in an isolated JS world: page scripts can't see or call it, and no
# message handler is ever exposed to web pages (exposing one crashes WebKit on e.g. TikTok).
PW_FIELDS = r"""
  const pw = [...document.querySelectorAll('input[type=password]')].filter(e => e.offsetParent !== null)[0];
  const user = pw && [...(pw.form || document).querySelectorAll('input[type=email],input[type=text],input[autocomplete=username],input:not([type])')]
      .filter(e => e.offsetParent !== null && (e.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING)).pop();
"""
PW_READ = "(() => {" + PW_FIELDS + " return pw && pw.value ? JSON.stringify({username: user ? user.value : '', password: pw.value}) : ''; })()"
PW_HAS_FORM = "(() => {" + PW_FIELDS + " return !!pw; })()"
PW_FILL = "(() => {" + PW_FIELDS + """ if (!pw) return false;
  const set = (el, v) => { el.focus(); el.value = v; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); };
  if (user) set(user, %s); set(pw, %s); return true; })()"""


def favicon_data_url(page_url):
    """Fetch a site's favicon: <link rel=icon> from its HTML, else /favicon.ico."""
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(page_url))

    class P(HTMLParser):
        icons = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "link" and a.get("href") and re.search(r"\bicon\b", a.get("rel", ""), re.I):
                size = int((a.get("sizes") or "32x").split("x")[0] or 32) if (a.get("sizes") or "").split("x")[0].isdigit() else 32
                score = 256 if a["href"].endswith(".svg") else min(size, 256)
                self.icons.append((score, a["href"]))

    candidates = []
    try:
        body, _, final = fetch(origin + "/", limit=400_000, timeout=8, accept="text/html")
        p = P(); p.icons = []; p.feed(body.decode("utf-8", "replace"))
        candidates = [urllib.parse.urljoin(final, h) for _, h in sorted(p.icons, reverse=True)[:3]]
    except Exception:
        pass
    for u in candidates + [origin + "/favicon.ico"]:
        try:
            data, ctype, _ = fetch(u, limit=400_000, timeout=8)
            if len(data) > 60 and (ctype.startswith("image/") or re.search(r"\.(ico|png|svg|gif|jpe?g|webp)(\?|$)", u)):
                if not ctype.startswith("image/"):
                    ctype = "image/x-icon"
                return f"data:{ctype};base64,{base64.b64encode(data).decode()}"
        except Exception:
            continue
    return None


# ───────────────────────────── pages rendered by the browser ─────────────────────────────
def page_html(title, heading, body, actions="", icon="⚠"):
    return f"""<!doctype html><html><head><meta charset=utf-8><title>{html.escape(title)}</title>
<meta name=color-scheme content="dark light"><style>
body{{font:15px/1.55 system-ui,sans-serif;background:#0d1210;color:#dfe8e3;display:grid;place-items:center;min-height:100vh;margin:0}}
main{{max-width:560px;padding:32px}} .i{{font-size:34px;opacity:.7}} h1{{font-size:21px;font-weight:600;margin:10px 0 8px}}
p{{color:#a9b8b0}} code{{font-size:13px;color:#cfe0d6;word-break:break-all}} a.b{{display:inline-block;margin:14px 10px 0 0;padding:8px 14px;border-radius:8px;
background:#8fb39b;color:#0b1510;text-decoration:none;font-weight:600}} a.s{{background:transparent;color:#a9b8b0;border:1px solid #33413a}}
@media (prefers-color-scheme: light){{body{{background:#f2f5f3;color:#1b2420}} p{{color:#4c5a53}} code{{color:#2d3b34}}}}
</style></head><body><main><div class=i>{icon}</div><h1>{html.escape(heading)}</h1>{body}{actions}</main></body></html>"""


# ───────────────────────────── one browser tab ─────────────────────────────
class TorProcess:
    """tor for Tor windows: the copy shipped next to Quicksilver (tor/tor), else the system's tor. Only Tor windows use its SOCKS port."""

    def __init__(self, app):
        self.app, self.proc, self.port, self.ready, self.status = app, None, 0, False, ""

    def binary(self):
        bundled = os.path.join(HERE, "tor", "tor")
        return bundled if os.access(bundled, os.X_OK) else shutil.which("tor")

    def set(self, text):
        self.status = text
        for w in self.app.get_windows():
            if getattr(w, "tor", False):
                w.show_tor_status()

    def start(self):
        if self.proc and self.proc.poll() is None:
            return
        if not self.port:
            import socket
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                self.port = s.getsockname()[1]
        exe = self.binary()
        if not exe:
            self.set("Tor isn't installed. Install the tor package to use Tor windows.")
            return
        data = os.path.join(DATA, "tor")
        os.makedirs(data, mode=0o700, exist_ok=True)
        args = [exe, "--SocksPort", str(self.port), "--DataDirectory", data, "--ClientOnly", "1", "--AvoidDiskWrites", "1",
                "--Log", "notice stdout", "--__OwningControllerProcess", str(os.getpid())]
        geo = os.path.join(HERE, "tor", "data", "geoip")
        if os.path.exists(geo):
            args += ["--GeoIPFile", geo, "--GeoIPv6File", geo + "6"]
        try:
            env = dict(os.environ)
            if os.path.dirname(exe) == os.path.join(HERE, "tor"):
                env["LD_LIBRARY_PATH"] = os.path.dirname(exe) + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, bufsize=1, env=env)
        except OSError as e:
            self.set(f"Tor couldn't be started: {e}")
            return
        self.set("Connecting to Tor…")
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        for line in proc.stdout:
            m = re.search(r"Bootstrapped (\d+)%", line)
            if not m:
                continue
            pct = int(m.group(1))
            GLib.idle_add(self._ready if pct >= 100 else (lambda p=pct: (self.set(f"Connecting to Tor… {p}%"), False)[1]))
        GLib.idle_add(self._stopped)

    def _ready(self):
        if not self.ready:
            self.ready = True
            self.set("")
            for t in self.app.all_tabs():
                if t.win.tor and getattr(t, "tor_pending", None):
                    url, t.tor_pending = t.tor_pending, None
                    t.load(url)
        return False

    def _stopped(self):
        self.set("Tor stopped. Open a new Tor window to reconnect." if self.ready else "Tor stopped before it connected.")
        self.ready = False
        return False

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Tab:
    def __init__(self, win, view=None, url=None, lazy_title=None):
        self.win, self.app = win, win.app
        self.pinned = False
        self.group = ""
        self.cert = None
        self.lazy_url = None
        self.favicon = None
        self.view = view or win.new_view()
        self._wire()
        self.row = self._make_row()
        if lazy_title is not None:  # restored tab: load when first selected
            self.lazy_url = url
            self.title.set_text(lazy_title or url)
        elif url:
            self.load(url)

    # ---- sidebar row
    def _make_row(self):
        row = Gtk.ListBoxRow()
        row.tab = self
        box = Gtk.Box(spacing=8)
        box.get_style_context().add_class("tab")
        self.icon = icon("page")
        self.title = Gtk.Label(label="New Tab", xalign=0)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.title.set_hexpand(True)
        self.audio = icon_button("audio", "Mute tab", self.toggle_mute, 14)
        self.audio.set_no_show_all(True)
        self.close_btn = icon_button("close", "Close tab (Ctrl+W)", lambda: self.win.close_tab(self), 14)
        self.close_btn.get_style_context().add_class("tab-close")
        self.spinner = Gtk.Spinner()
        self.spinner.set_no_show_all(True)
        for w in (self.spinner, self.icon, self.title, self.audio, self.close_btn):
            box.pack_start(w, w is self.title, w is self.title, 0)
        ev = Gtk.EventBox()
        ev.add(box)
        ev.connect("button-press-event", self._row_click)
        # new tabs slide down into place; closed tabs fold away (see BrowserWindow.add_tab / close_tab)
        self.revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, transition_duration=160)
        self.revealer.add(ev)
        row.add(self.revealer)
        row.set_can_focus(False)
        # drag to reorder
        row.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [Gtk.TargetEntry.new("qs-tab", Gtk.TargetFlags.SAME_APP, 0)], Gdk.DragAction.MOVE)
        row.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("qs-tab", Gtk.TargetFlags.SAME_APP, 0)], Gdk.DragAction.MOVE)
        row.connect("drag-data-get", lambda w, ctx, data, *_: data.set(data.get_target(), 8, str(id(self)).encode()))
        row.connect("drag-data-received", self._drop)
        row.show_all()
        return row

    def _drop(self, row, ctx, x, y, data, info, t):
        src = next((tb for tb in self.win.tabs if str(id(tb)) == data.get_data().decode()), None)
        if src and src is not self:
            self.win.move_tab(src, self.win.tabs.index(self))

    def _row_click(self, w, ev):
        if ev.button == 3:
            self.win.tab_menu(self, ev)
            return True
        if ev.button == 2:
            self.win.close_tab(self)
            return True
        return False

    def set_pinned(self, pinned):
        self.pinned = pinned
        self.close_btn.set_visible(not pinned)
        self.row.get_style_context().add_class("pinned") if pinned else self.row.get_style_context().remove_class("pinned")
        self.win.sort_tabs()

    def toggle_mute(self):
        self.view.set_is_muted(not self.view.get_is_muted())
        self._audio_changed()

    def _audio_changed(self, *_):
        playing, muted = self.view.is_playing_audio(), self.view.get_is_muted()
        self.audio.set_visible(playing or muted)
        set_icon(self.audio.get_image(), "muted" if muted else "audio", 14)
        self.audio.set_tooltip_text("Unmute tab" if muted else "Mute tab")

    # ---- navigation
    def set_channels(self, uri):
        self.set_bridge(uri.startswith("quicksilver://app/"))
        self.set_cinnabar(uri.startswith("quicksilver://cinnabar/"))
        self.set_extpage(uri.startswith(("chrome-extension://", "moz-extension://")) and not self.win.private)

    def set_extpage(self, on):
        """Extension pages opened in a tab (options, new-tab overrides) get the chrome.* API channel."""
        if on != getattr(self, "extpage_on", False):
            ucm = self.view.get_user_content_manager()
            ucm.register_script_message_handler_with_reply("qsext", None) if on else ucm.unregister_script_message_handler("qsext")
            self.extpage_on = on

    def set_cinnabar(self, on):
        """Cinnabar pages get one tiny, unprivileged channel: tell Quicksilver who is signed in (display only)."""
        if on != getattr(self, "cinnabar_on", False):
            ucm = self.view.get_user_content_manager()
            ucm.register_script_message_handler("qsCinnabar") if on else ucm.unregister_script_message_handler("qsCinnabar")
            self.cinnabar_on = on

    def _cinnabar_msg(self, ucm, value):
        if not (self.view.get_uri() or "").startswith("quicksilver://cinnabar/"):
            return
        try:
            js = value.get_js_value() if hasattr(value, "get_js_value") else value  # 4.1 wraps it in a JavascriptResult
            msg = json.loads(json.loads(js.to_json(0)))
            if "lockdown" in msg and (self.view.get_uri() or "").startswith("quicksilver://cinnabar/forms.html"):
                self.win.set_lockdown(self if msg["lockdown"] else None); return
            acc = msg.get("account")
            if acc is not None:
                acc = {k: str(acc.get(k) or "")[:120] for k in ("name", "email")}
        except Exception as e:
            print("qsCinnabar: bad message", e, file=sys.stderr)
            return
        if acc != self.app.store.kv_get("cinnabar_account"):
            (self.app.store.kv_set("cinnabar_account", acc) if acc else self.app.store.kv_remove("cinnabar_account"))
            self.app.emit("storage", [{"cinnabar_account": {"newValue": acc}}, "local"])
            if getattr(self.app, "sync", None):
                self.app.sync.account_changed()

    def set_bridge(self, on):
        """Expose the privileged bridge only while a quicksilver:// page is loaded."""
        if on != self.bridged:
            ucm = self.view.get_user_content_manager()
            ucm.register_script_message_handler_with_reply("qs", None) if on else ucm.unregister_script_message_handler("qs")
            self.bridged = on

    def load(self, url):
        self.lazy_url = None
        if self.win.tor and not self.app.tor.ready and url.startswith(("http:", "https:")):
            self.tor_pending = url
            return
        url = self.app.upgrade(url)
        self.set_channels(url)
        self.app.trusted_nav.add(id(self.view))
        self.view.load_uri(url)

    def ensure_loaded(self):
        if self.lazy_url:
            self.load(self.lazy_url)

    @property
    def uri(self):
        return self.lazy_url or self.view.get_uri() or ""

    # ---- WebKit signals
    def _wire(self):
        v = self.view
        v.connect("notify::title", self._title_changed)
        v.connect("notify::uri", lambda *_: self.win.tab_updated(self))
        v.connect("notify::estimated-load-progress", lambda *_: self.win.tab_updated(self, progress=True))
        v.connect("notify::favicon", self._favicon_changed)
        v.connect("notify::is-playing-audio", self._audio_changed)
        v.connect("notify::is-muted", self._audio_changed)
        v.connect("load-changed", self._load_changed)
        v.connect("load-failed", self._load_failed)
        v.connect("load-failed-with-tls-errors", self._tls_failed)
        v.connect("decide-policy", self._decide_policy)
        v.connect("create", self._create)
        v.connect("permission-request", self._permission)
        v.connect("web-process-terminated", self._crashed)
        v.connect("mouse-target-changed", self._hover)
        v.connect("enter-fullscreen", lambda *_: (self.win.set_chrome_visible(False), False)[1])
        v.connect("leave-fullscreen", lambda *_: (self.win.set_chrome_visible(True), False)[1])
        v.connect("close", lambda *_: self.win.close_tab(self))
        v.get_user_content_manager().connect("script-message-with-reply-received::qs", self._bridge)
        v.get_user_content_manager().connect("script-message-received::qsCinnabar", self._cinnabar_msg)
        if not self.win.private:
            self.app.safe(lambda: self.app.ext.attach(v.get_user_content_manager(), self))
        self.bridged = False
        v.connect("submit-form", self._submit_form)
        self.assist = []   # Mercury Assistant's answers for this tab
        v.get_user_content_manager().register_script_message_handler_in_world("qsAssist", "qsassist")   # WebKit drops a script world nothing is registered in, and the remembered selection with it
        v.connect("context-menu", lambda *a: self.win.assist.menu(*a))

    def _title_changed(self, *_):
        if self.lazy_url:
            return
        t = self.view.get_title() or display_url(self.view.get_uri()) or "New Tab"
        if (self.view.get_uri() or "").startswith(HOME_URL):
            t = "New Tab"
        self.title.set_text(t)
        self.row.set_tooltip_text(t)
        uri = self.view.get_uri() or ""
        if not self.win.private and uri.startswith("http") and self.app.prefs["history_enabled"]:
            self.app.store.set_title(uri, t)
        self.win.tab_updated(self)

    def _favicon_changed(self, *_):
        surf = self.view.get_favicon()
        if surf:
            try:
                pb = Gdk.pixbuf_get_from_surface(surf, 0, 0, surf.get_width(), surf.get_height())
                self.icon.set_from_pixbuf(pb.scale_simple(16, 16, GdkPixbuf.InterpType.BILINEAR))
                return
            except Exception:
                pass
        set_icon(self.icon, "page")

    def _load_changed(self, view, event):
        loading = event != WebKit2.LoadEvent.FINISHED
        self.spinner.set_visible(loading)
        self.icon.set_visible(not loading)
        (self.spinner.start if loading else self.spinner.stop)()
        uri = view.get_uri() or ""
        if event == WebKit2.LoadEvent.STARTED:
            self.win.hide_infobar(self)
        if event == WebKit2.LoadEvent.COMMITTED:
            self.app.trusted_nav.discard(id(view))
            if not self.win.tor and view.get_settings() is not self.app.site_settings(uri):
                view.set_settings(self.app.site_settings(uri))
            self.set_channels(uri)
            ok, self.cert, errs = view.get_tls_info()
            if uri.startswith("quicksilver://app/"):
                self.icon.set_from_file(os.path.join(HERE, "branding", "quicksilver-16.png"))
            elif uri.startswith("quicksilver://cinnabar/"):
                self.icon.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(os.path.join(CINNABAR, "assets", "mark.png"), 16, 16))
            if not self.win.private and uri.startswith("http") and self.app.prefs["history_enabled"]:
                self.app.store.add_visit(uri, view.get_title() or "")
            z = self.app.store.kv_get("zoom:" + (urllib.parse.urlsplit(uri).hostname or ""))
            view.set_zoom_level(z or self.app.prefs["default_zoom"])
        self.win.tab_updated(self)
        if event in (WebKit2.LoadEvent.COMMITTED, WebKit2.LoadEvent.FINISHED):
            self.app.safe(lambda: self.app.ext.tab_event("updated", self, {"status": "complete" if event == WebKit2.LoadEvent.FINISHED else "loading", "url": uri}))
        if event == WebKit2.LoadEvent.FINISHED:
            self.app.save_session_soon()
            if uri.startswith("https://") and not self.win.private:
                self._offer_fill(uri)

    def _load_failed(self, view, event, uri, error):
        if error.matches(WebKit2.network_error_quark(), WebKit2.NetworkError.CANCELLED) or \
           error.matches(WebKit2.policy_error_quark(), WebKit2.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE):
            return False
        host = urllib.parse.urlsplit(uri).hostname or uri
        if uri.startswith("https://") and host in self.app.upgraded and host not in self.app.http_only:
            self.app.http_only.add(host)  # the site has no working HTTPS: use http
            GLib.idle_add(lambda: (self.load("http://" + uri[8:]), False)[1])
            return True
        offline = not Gio.NetworkMonitor.get_default().get_network_available()
        body = (f"<p>{'You appear to be offline. Check your network connection.' if offline else 'Quicksilver couldn’t load this page.'}</p>"
                f"<p><code>{html.escape(uri)}</code></p><p>{html.escape(error.message)}</p>")
        view.load_alternate_html(page_html(f"Problem loading {host}", "This page can’t be reached" if not offline else "No internet connection", body,
                                           f'<a class=b href="{html.escape(uri)}">Try again</a>'), uri, None)
        return True

    def _tls_failed(self, view, uri, cert, errors):
        host = urllib.parse.urlsplit(uri).hostname or ""
        self.app.pending_certs[host] = cert
        names = [n for n, f in (("not trusted (unknown issuer)", Gio.TlsCertificateFlags.UNKNOWN_CA),
                                ("issued for a different site", Gio.TlsCertificateFlags.BAD_IDENTITY),
                                ("expired", Gio.TlsCertificateFlags.EXPIRED), ("not yet valid", Gio.TlsCertificateFlags.NOT_ACTIVATED),
                                ("revoked", Gio.TlsCertificateFlags.REVOKED), ("insecure algorithm", Gio.TlsCertificateFlags.INSECURE)) if errors & f]
        body = (f"<p>The certificate for <b>{html.escape(host)}</b> is {html.escape(', '.join(names) or 'invalid')}. "
                "Someone could be impersonating the site to steal passwords or other information.</p><p><code>" + html.escape(uri) + "</code></p>")
        proceed = "quicksilver-proceed:" + urllib.parse.quote(uri, safe="")
        view.load_alternate_html(page_html("Security risk", "Your connection is not secure", body,
                                           f'<a class=b href="javascript:history.back()">Go back</a><a class="b s" href="{proceed}">Accept the risk and continue</a>', "🔒"), uri, None)
        return True

    def _decide_policy(self, view, decision, dtype):
        T = WebKit2.PolicyDecisionType
        if dtype in (T.NAVIGATION_ACTION, T.NEW_WINDOW_ACTION):
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri()
            site = self.app.site_settings(uri)
            if dtype == T.NAVIGATION_ACTION and not self.win.tor and site is not self.app.web_settings and site is not view.get_settings():
                view.set_settings(site)
            if self.win.lockdown is self and not uri.startswith("quicksilver://cinnabar/forms.html"):   # Lockdown: the test page only
                decision.ignore(); return True
            if app_scheme(uri):
                decision.ignore()
                self.app.open_app_link(uri, self, typed=id(view) in self.app.trusted_nav)
                return True
            if uri.startswith("quicksilver-proceed:"):
                target = urllib.parse.unquote(uri.split(":", 1)[1])
                host = urllib.parse.urlsplit(target).hostname or ""
                cert = self.app.pending_certs.pop(host, None)
                if cert:
                    view.get_context().allow_tls_certificate_for_host(cert, host)
                    GLib.idle_add(lambda: (self.load(target), False)[1])
                decision.ignore()
                return True
            if uri.startswith(CINNABAR_VERIFY) and not self.win.private:
                decision.ignore()
                self.app.cinnabar_verify(uri, self)
                return True
            # web pages may not navigate into Quicksilver's own privileged pages
            current = view.get_uri() or ""
            # (Cinnabar runs collaborative content, so it can't navigate into the bridge pages either)
            if id(view) not in self.app.trusted_nav and (
                    (uri.startswith("quicksilver:") and current.startswith(("http", "file")))
                    or (uri.startswith("quicksilver://app/") and current.startswith("quicksilver://cinnabar/")
                        and not uri.startswith(WELCOME_URL))):
                decision.ignore()
                return True
            if uri.startswith("quicksilver://") and action.get_frame_name() is None:
                self.set_channels(uri)
            if dtype == T.NAVIGATION_ACTION and action.get_navigation_type() == WebKit2.NavigationType.LINK_CLICKED and uri.startswith("http://"):
                up = self.app.upgrade(uri)
                if up != uri:
                    decision.ignore()
                    GLib.idle_add(lambda: (self.load(up), False)[1])
                    return True
            mods = action.get_modifiers()
            if dtype == T.NEW_WINDOW_ACTION or action.get_mouse_button() == 2 or (mods & Gdk.ModifierType.CONTROL_MASK and action.get_mouse_button() == 1):
                if action.get_mouse_button() in (1, 2) or dtype == T.NEW_WINDOW_ACTION:
                    background = action.get_mouse_button() == 2 or bool(mods & Gdk.ModifierType.CONTROL_MASK)
                    self.win.open_tab(uri, after=self, select=not background)
                    decision.ignore()
                    return True
        elif dtype == T.RESPONSE:
            if not decision.is_mime_type_supported() and decision.get_response().get_uri().startswith(("http", "file", "data", "blob")):
                decision.download()
                return True
        return False

    def _create(self, view, action):
        # pop-ups (window.open / target=_blank with opener): a related view keeps the opener link
        new = WebKit2.WebView(related_view=view, user_content_manager=WebKit2.UserContentManager(), settings=view.get_settings())
        tab = self.win.add_tab(Tab(self.win, view=new), after=self, select=True)
        new.connect("ready-to-show", lambda *_: self.win.select_tab(tab))
        return new

    def _permission(self, view, req):
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(view.get_uri() or ""))
        if origin.startswith("quicksilver://"):
            req.allow(); return True
        kinds = []
        if isinstance(req, WebKit2.GeolocationPermissionRequest):
            kinds = [("geolocation", "know your location")]
        elif isinstance(req, WebKit2.NotificationPermissionRequest):
            kinds = [("notifications", "show notifications")]
        elif isinstance(req, WebKit2.UserMediaPermissionRequest):
            if WebKit2.user_media_permission_is_for_video_device(req):
                kinds.append(("camera", "use your camera"))
            if WebKit2.user_media_permission_is_for_audio_device(req):
                kinds.append(("microphone", "use your microphone"))
        elif isinstance(req, WebKit2.DeviceInfoPermissionRequest):
            # device list follows the camera/microphone decision
            ok = self.app.store.perm_get(origin, "camera") or self.app.store.perm_get(origin, "microphone")
            (req.allow if ok else req.deny)(); return True
        elif isinstance(req, WebKit2.WebsiteDataAccessPermissionRequest):
            kinds = [("storage-access", f"use cookies on {req.get_requesting_domain()}")]
        elif isinstance(req, WebKit2.PointerLockPermissionRequest):
            req.allow(); return True
        else:
            kinds = [("other", "use a browser feature")]
        decided = [self.app.store.perm_get(origin, k) for k, _ in kinds]
        defaults = [self.app.prefs.get(f"perm_{k}", "ask") for k, _ in kinds]
        if all(d is True for d in decided):
            req.allow(); return True
        if any(d is False for d in decided) or any(d == "block" for d in defaults):
            req.deny(); return True
        what = " and ".join(t for _, t in kinds)
        self.win.ask(self, f"{urllib.parse.urlsplit(origin).netloc} wants to {what}.",
                     [("Block", lambda remember: self._decide_perm(req, origin, kinds, False, remember)),
                      ("Allow", lambda remember: self._decide_perm(req, origin, kinds, True, remember))],
                     remember=True, on_dismiss=req.deny)
        return True

    def _decide_perm(self, req, origin, kinds, allow, remember):
        if remember and not self.win.private:
            for k, _ in kinds:
                self.app.store.perm_set(origin, k, allow)
        (req.allow if allow else req.deny)()

    def _crashed(self, view, reason):
        uri = view.get_uri() or ""
        print(f"quicksilver: web process for {uri} terminated ({reason.value_nick})", file=sys.stderr)
        # WebKitGTK has intermittent engine crashes on some sites; retry before giving up.
        now = time.monotonic()
        self.crashes = [t for t in getattr(self, "crashes", []) if now - t < 30] + [now]
        if reason == WebKit2.WebProcessTerminationReason.CRASHED and len(self.crashes) <= 2 and uri.startswith("http"):
            GLib.timeout_add(300, lambda: (self.load(uri), False)[1])
            return
        msg = "ran out of memory" if reason == WebKit2.WebProcessTerminationReason.EXCEEDED_MEMORY_LIMIT else "crashed"
        view.load_alternate_html(page_html("Tab crashed", "This tab " + msg,
                                           "<p>Only this tab was affected — the rest of Quicksilver is still running.</p>",
                                           f'<a class=b href="{html.escape(uri)}">Reload</a>', "☹"), uri, None)

    def _hover(self, view, hit, mods):
        self.win.show_status(hit.get_link_uri() if hit.context_is_link() else "")

    # ---- privileged bridge for quicksilver:// pages
    def _bridge(self, ucm, value, reply):
        uri = self.view.get_uri() or ""
        if not uri.startswith("quicksilver://app/"):
            reply.return_error_message("Not allowed")
            return True
        try:
            msg = json.loads(value.to_json(0))
            self.app.bridge.handle(self, msg.get("m"), msg.get("a") or {}, lambda result: self._reply(reply, value, result),
                                   lambda err: reply.return_error_message(str(err)))
        except Exception as e:
            reply.return_error_message(str(e))
        return True

    @staticmethod
    def _reply(reply, value, result):
        reply.return_value(JavaScriptCore.Value.new_from_json(value.get_context(), json.dumps(result)))

    # ---- passwords: read on form submit, offer to fill on login pages (system keyring)
    def _origin(self, uri):
        return "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(uri))

    def _submit_form(self, view, request):
        uri = view.get_uri() or ""
        if self.win.private or not uri.startswith("https://") or not self.app.prefs["save_passwords"] or not self.app.ext.saves_passwords():
            request.submit(); return
        origin = self._origin(uri)

        def got(o, r, *_):
            try:
                val = o.evaluate_javascript_finish(r).to_string()
            except Exception:
                val = ""
            request.submit()
            creds = json.loads(val) if val else None
            if not creds:
                return
            user, pw = creds["username"], creds["password"]
            if any(u == user and p == pw for u, p in self.app.safe(lambda: pw_lookup(origin), [])):
                return
            self.win.ask(self, f"Save password for {user or 'this account'} on {urllib.parse.urlsplit(origin).netloc}? It is stored encrypted in your system keyring.",
                         [("Not now", lambda r: None), ("Save", lambda r: self.app.safe(lambda: pw_store(origin, user, pw)))])
        view.evaluate_javascript(PW_READ, -1, "qspw", None, None, got, None)

    def _offer_fill(self, uri):
        origin = self._origin(uri)
        creds = self.app.safe(lambda: pw_lookup(origin), [])
        if not creds:
            return

        def has_form(o, r, *_):
            try:
                if not o.evaluate_javascript_finish(r).to_boolean():
                    return
            except Exception:
                return
            user, pw = creds[0]
            self.win.ask(self, f"Fill saved login for {user or urllib.parse.urlsplit(origin).netloc}?",
                         [("Fill", lambda r: self.view.evaluate_javascript(PW_FILL % (json.dumps(user), json.dumps(pw)), -1, "qspw", None, None, None))])
        self.view.evaluate_javascript(PW_HAS_FORM, -1, "qspw", None, None, has_form, None)


# ───────────────────────────── bridge API for internal pages ─────────────────────────────
class Bridge:
    def __init__(self, app):
        self.app = app

    def handle(self, tab, m, a, ok, fail):
        s, app = self.app.store, self.app
        if m.startswith("ext."):
            return self.ext_cmd(tab, m[4:], a, ok, fail)
        if m.startswith("sync."):
            return self.sync_cmd(tab, m[5:], a, ok, fail)
        if m.startswith("weather."):
            W = mercury_weather()
            if m == "weather.about":
                return ok(W and {"source": W.SOURCE, "license": W.LICENSE, "geonames": W.GEONAMES})
            if W is None:
                return fail("This copy of Quicksilver has no weather")
            work = {"weather.find": lambda: [{"name": c["name"], "label": W.full(c), "lat": c["lat"], "lon": c["lon"], "tz": c["tz"]} for c in W.find(str(a.get("text") or "")[:80])],
                    "weather.get": lambda: home_weather(W, a)}[m]
            return in_thread(work, lambda r, err: fail(err) if err else ok(r))
        if m == "kv.get":
            keys = a.get("keys")
            if keys is None:
                ok({r[0]: json.loads(r[1]) for r in s.db.execute("SELECT key,value FROM kv WHERE key NOT LIKE 'fav:%'")})
            else:
                defaults = keys if isinstance(keys, dict) else {}
                keys = [keys] if isinstance(keys, str) else list(keys)
                ok({k: v for k in keys if (v := s.kv_get(k, defaults.get(k))) is not None})
        elif m == "kv.set":
            changes = {}
            for k, v in a["items"].items():
                changes[k] = {"oldValue": s.kv_get(k), "newValue": v}
                s.kv_set(k, v)
            ok(None)
            app.emit("storage", [changes, "local"])
            if "settings" in changes:
                app.apply_look()
        elif m == "kv.remove":
            keys = [a["keys"]] if isinstance(a["keys"], str) else a["keys"]
            for k in keys:
                s.kv_remove(k)
            ok(None)
            app.emit("storage", [{k: {"newValue": None} for k in keys}, "local"])
            app.apply_look()
        elif m.startswith("bm."):
            fn = {"bm.children": lambda: s.bm_children(a["id"]), "bm.get": lambda: [s.bm_get(a["id"])],
                  "bm.subtree": lambda: [s.bm_subtree(a["id"])], "bm.create": lambda: s.bm_create(**a),
                  "bm.update": lambda: s.bm_update(a.pop("id"), **a), "bm.move": lambda: s.bm_move(a.pop("id"), **a),
                  "bm.remove": lambda: s.bm_remove(a["id"]), "bm.search": lambda: s.bm_search(**a)}[m]
            ok(fn())
            if m in ("bm.create", "bm.update", "bm.move", "bm.remove"):
                app.emit("bookmarks", [])
                app.bookmarks_changed()
        elif m == "msg":
            t = a.get("type")
            if t == "homeFolder":
                ok("home")
            elif t == "favicon":
                self.favicon(a.get("url", ""), ok)
            elif t == "suggest":
                self.suggest(a.get("engine") or app.prefs["engine"], a.get("query", ""), ok)
            else:
                fail(f"unknown message {t}")
        elif m == "net.text":
            url = re.sub(r"^webcal:", "https:", a["url"], flags=re.I)
            if not url.startswith(("https://", "http://")):
                return fail("Only http(s) and webcal addresses are allowed")
            in_thread(lambda: fetch(url)[0].decode("utf-8", "replace"), lambda r, e: fail(e) if e else ok(r))
        elif m == "tabs.current":
            ok({"id": id(tab), "url": tab.uri, "incognito": tab.win.private})
        elif m == "tabs.update":
            target = app.tab_by_id(a.get("id")) or tab
            if a.get("url"):
                target.load(to_url(a["url"]) or a["url"])
            ok({"id": id(target)})
        elif m == "tabs.create":
            t = tab.win.open_tab(to_url(a.get("url") or "") or HOME_URL, after=tab, select=a.get("active", True))
            ok({"id": id(t)})
        elif m == "windows.create":
            w = app.new_window(private=bool(a.get("incognito")), url=a.get("url"))
            ok({"id": id(w)})
        elif m == "search.get":
            default = app.prefs["engine"]
            ok([{"name": n, "isDefault": n == default, "favIconUrl": None} for n in ENGINES])
        elif m == "search.search":
            target = app.tab_by_id(a.get("tabId")) or tab
            target.load(app.search_url(a["query"], a.get("engine")))
            ok(None)
        elif m == "prefs.reset":
            s.kv_remove("prefs")
            app.apply_prefs(); app.apply_blocking()
            ok(app.prefs)
        elif m == "prefs.get":
            ok(app.prefs)
        elif m == "prefs.set":
            p = s.kv_get("prefs", {}) or {}
            p.update(a)
            s.kv_set("prefs", p)
            app.apply_prefs()
            if getattr(app, "sync", None):
                app.sync.soon(5)
            if "adblock" in a:
                app.apply_blocking()
            for w in app.get_windows():
                if "assistant" in a and isinstance(w, BrowserWindow):
                    w.b_assist.set_visible(w.assist.allowed())
                    if not w.assist.allowed(): w.assist.hide()
            ok(app.prefs)
        elif m == "history.search":
            ok(s.history(a.get("text", ""), a.get("limit", 300), a.get("start", 0), a.get("end")))
        elif m == "history.delete":
            s.delete_history(url=a.get("url"), start=a.get("start"), end=a.get("end"))
            ok(None)
        elif m == "downloads.list":
            ok(app.downloads_list())
        elif m == "downloads.action":
            app.download_action(a["id"], a["action"])
            ok(app.downloads_list())
        elif m == "data.clear":
            app.clear_data(a.get("types", []), a.get("range", 0), lambda: ok(None))
        elif m == "data.sites":
            app.list_site_data(ok)
        elif m == "data.removeSite":
            app.remove_site_data(a["domain"], lambda: ok(None))
        elif m == "perms.list":
            ok([dict(r) for r in s.db.execute("SELECT origin, type, allow FROM permissions ORDER BY origin")])
        elif m == "perms.remove":
            s.db.execute("DELETE FROM permissions WHERE origin=? AND type=?", (a["origin"], a["type"]))
            s.db.commit()
            ok(None)
        elif m == "passwords.list":
            ok(app.safe(pw_list, []))
        elif m == "passwords.delete":
            app.safe(lambda: pw_delete(a["origin"], a["username"]))
            ok(None)
        elif m == "bm.all":
            ok([dict(r) for r in s.db.execute("SELECT id, parent, title, url, added FROM bookmarks WHERE kind='bookmark' ORDER BY added DESC")])
        elif m == "import":
            in_thread(lambda: import_browser_data(a["from"]), lambda r, e: fail(e) if e else (ok(app.store_import(r)), app.emit("bookmarks", [])))
        elif m == "engine.info":
            ok(app.engine_info())
        elif m == "dialog.folder":
            ok(app.pick_folder(tab.win))
        elif m == "app.open":
            subprocess_open(a["path"])
            ok(None)
        else:
            fail(f"Unknown call {m}")

    def sync_cmd(self, tab, op, a, ok, fail):
        y = self.app.sync
        if not y:
            return fail("Sync is not part of this build")
        if op == "status":
            ok(y.status())
        elif op == "set":
            y.set_pref(a.get("kind"), a.get("on")); ok(y.status())
        elif op == "now":
            y.sync_now(); ok(y.status())
        elif op == "rename":
            y.rename(a.get("name")); ok(y.status())
        elif op == "forget":
            y.forget(a.get("id"), lambda err: fail(err) if err else ok(None))
        elif op == "open":
            url = a.get("url") or ""
            if url.startswith(("http:", "https:")):
                tab.win.open_tab(url, after=tab)
            ok(None)
        else:
            fail("Unknown command")

    def ext_cmd(self, tab, op, a, ok, fail):
        x = self.app.ext
        if op == "list":
            ok(x.list())
        elif op == "install":
            url = (a.get("url") or "").strip()
            x.install_from_url(url, parent=tab.win, done=lambda e, err: fail(err) if err else ok(x.describe(e) if e else None))
        elif op == "installFile":
            d = Gtk.FileChooserNative.new("Add extension from file", tab.win, Gtk.FileChooserAction.OPEN, "Add", "Cancel")
            f = Gtk.FileFilter(); f.set_name("Extensions (.crx, .xpi, .zip)")
            for pat in ("*.crx", "*.xpi", "*.zip"):
                f.add_pattern(pat)
            d.add_filter(f)
            if d.run() == Gtk.ResponseType.ACCEPT:
                x.install_from_url(d.get_filename(), parent=tab.win, done=lambda e, err: fail(err) if err else ok(x.describe(e) if e else None))
            else:
                ok(None)
        elif op == "folder":
            d = Gtk.FileChooserNative.new("Load unpacked extension", tab.win, Gtk.FileChooserAction.SELECT_FOLDER, "Load", "Cancel")
            if d.run() == Gtk.ResponseType.ACCEPT:
                x.install_from_url(d.get_filename(), parent=tab.win, done=lambda e, err: fail(err) if err else ok(x.describe(e) if e else None))
            else:
                ok(None)
        elif op == "toggle":
            x.set_enabled(a["id"], a.get("on", True)); ok(x.list())
        elif op == "remove":
            x.remove(a["id"]); ok(x.list())
        elif op == "options":
            e = x.get(a["id"]); p = e and x.options_page(e)
            if p:
                tab.win.open_tab(f"chrome-extension://{e.id}/{p}")
            ok(None)
        else:
            fail("Unknown command")

    def favicon(self, url, ok):
        host = urllib.parse.urlsplit(url).netloc
        if not host:
            return ok(None)
        key = "fav:" + host
        c = self.app.store.kv_get(key)
        if c and time.time() - c["ts"] < 14 * 86400:
            return ok(c["data"])
        waiting = self.app.fav_pending.setdefault(host, [])
        waiting.append(ok)
        if len(waiting) > 1:
            return

        def done(data, err):
            self.app.store.kv_set(key, {"data": data, "ts": time.time()})
            for cb in self.app.fav_pending.pop(host, []):
                cb(data)
        in_thread(lambda: favicon_data_url(url), done)

    def suggest(self, engine, query, ok):
        url = ENGINES.get(engine, ENGINES["Google"])[1].format(q=urllib.parse.quote(query))
        in_thread(lambda: json.loads(fetch(url, timeout=5)[0].decode("utf-8", "replace")),
                  lambda r, e: ok([str(x) for x in r[1][:8]] if r and isinstance(r, list) and len(r) > 1 else []))


def import_browser_data(source):
    """Read bookmarks + history from a local Firefox or Chrome/Chromium profile (read-only copies)."""
    import glob, shutil, tempfile
    home = os.path.expanduser("~")
    marks, visits = [], []
    if source == "firefox":
        dbs = sorted(glob.glob(f"{home}/.mozilla/firefox/*/places.sqlite") + glob.glob(f"{home}/.config/mozilla/firefox/*/places.sqlite"), key=os.path.getmtime)
        if not dbs:
            raise FileNotFoundError("No Firefox profile found")
        tmp = os.path.join(tempfile.mkdtemp(), "places.sqlite")
        shutil.copy(dbs[-1], tmp)  # Firefox keeps the live DB locked
        con = sqlite3.connect(tmp)
        marks = con.execute("SELECT b.title, p.url FROM moz_bookmarks b JOIN moz_places p ON p.id=b.fk WHERE b.type=1 AND p.url LIKE 'http%'").fetchall()
        visits = con.execute("SELECT p.url, p.title, v.visit_date/1e6 FROM moz_historyvisits v JOIN moz_places p ON p.id=v.place_id WHERE p.url LIKE 'http%' ORDER BY v.visit_date DESC LIMIT 20000").fetchall()
    elif source == "chrome":
        roots = [f"{home}/.config/{d}/Default" for d in ("google-chrome", "chromium", "BraveSoftware/Brave-Browser", "microsoft-edge", "vivaldi")]
        prof = next((r for r in roots if os.path.exists(os.path.join(r, "Bookmarks")) or os.path.exists(os.path.join(r, "History"))), None)
        if not prof:
            raise FileNotFoundError("No Chrome/Chromium profile found")
        if os.path.exists(os.path.join(prof, "Bookmarks")):
            def walk(n):
                if n.get("type") == "url" and n.get("url", "").startswith("http"):
                    marks.append((n.get("name", ""), n["url"]))
                for c in n.get("children", []):
                    walk(c)
            for root in json.load(open(os.path.join(prof, "Bookmarks"))).get("roots", {}).values():
                if isinstance(root, dict):
                    walk(root)
        if os.path.exists(os.path.join(prof, "History")):
            tmp = os.path.join(tempfile.mkdtemp(), "History")
            shutil.copy(os.path.join(prof, "History"), tmp)
            con = sqlite3.connect(tmp)
            # Chrome time: microseconds since 1601-01-01
            visits = con.execute("SELECT u.url, u.title, v.visit_time/1e6 - 11644473600 FROM visits v JOIN urls u ON u.id=v.url WHERE u.url LIKE 'http%' ORDER BY v.visit_time DESC LIMIT 20000").fetchall()
    else:
        raise ValueError("Unknown browser")
    return {"bookmarks": marks, "history": visits}


def subprocess_run(argv):
    import subprocess
    try: subprocess.Popen(argv, start_new_session=True)
    except OSError: pass


def subprocess_open(path):
    Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path, None) if path.startswith("/") else path, None)


# ───────────────────────────── a browser window ─────────────────────────────
# ---- Mercury Assistant: page summaries, questions about the page and writing tools, answered by Mercury's own local service
ASSIST_PORT, ASSIST_LIMIT = 8077, 12000   # the service reads this many characters of text at a time
WRITE_TOOLS = (("Proofread", "rewrite", "proofread"), ("Rewrite", "rewrite", "Make it read better and keep the meaning. Reply with the rewritten text only."),
               ("Friendly", "rewrite", "friendly"), ("Professional", "rewrite", "professional"), ("Concise", "rewrite", "concise"),
               ("Summary", "summarize", ""), ("Key points", "summarize", "key-points"), ("Table", "summarize", "table"))

ASSIST_PAGE_JS = r"""
let t = "", all = document.body ? document.body.innerText : "";
try { if (document.querySelectorAll("*").length < 20000) t = (new Readability(document.cloneNode(true)).parse() || {}).textContent || ""; } catch (e) {}
if (t.length < 400 || t.length < all.length * 0.15) t = all;
return {title: document.title, text: t.replace(/[ \t\u00a0]+/g, " ").replace(/\s*\n\s*\n\s*/g, "\n\n").trim().slice(0, 400000)};"""

# The selected text, or all of the text field being typed in. Passwords, codes and card fields are never read.
ASSIST_GRAB_JS = r"""
let d = document, e = d.activeElement;
for (;;) {
  if (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
  else if (e && e.localName === "iframe") { let c = null; try { c = e.contentDocument; } catch (x) {} if (!c) break; d = c; e = c.activeElement; }
  else break;
}
const area = e && e.localName === "textarea", line = e && e.localName === "input" && /^(text|search)$/.test(e.type);
if (e && (e.localName === "input" && !line || /password|one-time-code|cc-/.test(e.autocomplete || ""))) return null;
let s = null;
if (area || line) {
  let a = e.selectionStart, b = e.selectionEnd;
  if (a === b && area) { a = 0; b = e.value.length; }
  s = {el: e, a, b, text: e.value.slice(a, b), edit: !e.readOnly && !e.disabled};
} else {
  const g = d.getSelection(), host = e && e.isContentEditable ? e : null;
  if (g.rangeCount && !g.isCollapsed) s = {el: host, range: g.getRangeAt(0).cloneRange(), text: g.toString(), edit: !!host};
  else if (host) { const r = d.createRange(); r.selectNodeContents(host); s = {el: host, range: r, text: host.innerText, edit: true}; }
}
if (!s || !s.text.trim()) return null;
const all = window.qsPicked || (window.qsPicked = []), last = all[all.length - 1];
if (!(last && last.el === s.el && last.a === s.a && last.b === s.b && last.text === s.text)) all.push(s);
return {id: all.length - 1, text: s.text, edit: s.edit};"""

ASSIST_REPLACE_JS = r"""
const s = (window.qsPicked || [])[ID];
if (!s || !s.el || !s.el.isConnected) return "gone";
const d = s.el.ownerDocument, same = t => t.replace(/\s+/g, "") === s.text.replace(/\s+/g, "");
s.el.focus();
if (s.range) { const g = d.getSelection(); g.removeAllRanges(); g.addRange(s.range); if (!same(g.toString())) return "changed"; }
else { if (s.el.value.slice(s.a, s.b) !== s.text) return "changed"; s.el.setSelectionRange(s.a, s.b); }
return d.execCommand("insertText", false, TEXT) ? "ok" : "failed";"""


def assist_available():
    return bool(GLib.find_program_in_path("trident-assistant"))


def assist_parts(text, size=ASSIST_LIMIT - 500, most=6):
    """A long page in pieces the service can read whole, cut at line ends; (pieces, whether all of the page is in them)."""
    out = []
    while text and len(out) < most:
        cut = len(text) if len(text) <= size else max(text.rfind("\n", size // 2, size), text.rfind(". ", size // 2, size) + 1) or size
        if cut <= 0: cut = size
        out.append(text[:cut]); text = text[cut:].lstrip()
    return out, not text


def assist_pick(text, question, size=ASSIST_LIMIT - 500):
    """The parts of a long page that a question is about: the start, then the passages sharing the most words with it."""
    if len(text) <= size: return text
    bits, _ = assist_parts(text, 1400, 400)
    words = {w for w in re.findall(r"\w+", question.lower()) if len(w) > 2}
    score = lambda i: sum(len(w) * min(3, bits[i].lower().count(w)) for w in words)
    keep, room = {0}, size - len(bits[0])
    for i in sorted(range(1, len(bits)), key=lambda i: (-score(i), i)):
        if len(bits[i]) + 2 > room: break
        keep.add(i); room -= len(bits[i]) + 2
    return "\n\n".join(bits[i] for i in sorted(keep))


def assist_markup(text):
    """An answer's Markdown as label markup. Links stay plain text, so nothing a page put in an answer can be clicked."""
    def inline(s):
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`([^`]+)`", r"\1", GLib.markup_escape_text(s)))
    out, head = [], None
    for l in text.strip().split("\n"):
        s = l.strip()
        if s.startswith("|") and s.count("|") > 1:   # a table row: its first cell, then the others under their headings
            cells = [c.strip() for c in s.strip("|").split("|")]
            if head is None: head = cells; continue
            if all(re.fullmatch(r":?-+:?", c) for c in cells): continue
            out.append(f"<b>{inline(cells[0].replace('**', ''))}</b>" + "".join(f"\n{inline(k)}: {inline(c)}" for k, c in zip(head[1:], cells[1:]) if c) + "\n"); continue
        head = None
        m = re.match(r"#{1,6}\s+(.*)", s)
        out.append(f"<b>{inline(m[1].replace('**', ''))}</b>" if m else re.sub(r"^(\s*)[-*]\s+", "\\1•  ", inline(l)))
    return "\n".join(out).strip()


class AssistCall:
    """One request to the service. note(text) and got(words) then done(error or None) come back on the main loop."""
    def __init__(self, req, parts, note, got, done):
        self.dead, self.conn = False, None
        say = lambda fn, *a: GLib.idle_add(lambda: (None if self.dead else fn(*a), False)[1])

        def run():
            err = None
            try:
                if len(parts) > 1:
                    notes = []
                    for i, p in enumerate(parts):
                        say(note, f"Reading part {i + 1} of {len(parts)}…")
                        notes.append("".join(self._words({**req, "style": "", "text": p})))
                    say(note, "")
                    req["text"] = "\n\n".join(notes)
                else:
                    req["text"] = parts[0]
                for w in self._words(req): say(got, w)
            except ConnectionRefusedError: err = "Mercury Assistant isn't running. It starts when you sign in to Mercury."
            except Exception as e: err = str(e) or "Mercury Assistant stopped answering."
            say(done, err)
        threading.Thread(target=run, daemon=True).start()

    def _words(self, req):
        if self.dead: return
        body = {**req, "text": re.sub(r"</?\s*data\s*>", "", req["text"], flags=re.I)}   # the service marks page text with this tag, so a page can't close it early
        self.conn = c = http.client.HTTPConnection("127.0.0.1", ASSIST_PORT, timeout=600)
        try:
            c.request("POST", "/v1/task", json.dumps(body).encode(), {"Content-Type": "application/json"})
            r = c.getresponse()
            if r.status != 200:
                try: why = json.loads(r.read())["error"]["message"]
                except (ValueError, KeyError, TypeError): why = f"Mercury Assistant couldn't answer ({r.status})."
                raise RuntimeError(why)
            for l in r:
                if self.dead: return
                l = l.decode("utf-8", "replace").strip()
                if l == "data: [DONE]": return
                if not l.startswith("data: {"): continue
                d = json.loads(l[6:])
                if d.get("error"): raise RuntimeError(d["error"].get("message") or "Mercury Assistant stopped answering.")
                w = d["choices"][0]["delta"].get("content")
                if w: yield w
            raise RuntimeError("The answer was cut off.")
        finally: c.close()

    def stop(self):
        self.dead = True
        try: self.conn and self.conn.sock and self.conn.sock.shutdown(2)
        except OSError: pass


class AssistPanel(Gtk.EventBox):
    """The Assistant beside the page. Every tab keeps its own answers, in memory only."""
    def __init__(self, win):
        super().__init__()
        self.win, self.app, self.picked, self.labels = win, win.app, None, {}
        self.set_halign(Gtk.Align.END); self.set_size_request(396, -1); self.set_no_show_all(True)
        self.set_visible_window(False)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10); self.add(col); col.get_style_context().add_class("assist")
        top = Gtk.Box(spacing=8); col.pack_start(top, False, False, 0)
        top.pack_start(icon("assistant", 16, "#ffffff"), False, False, 0)
        t = Gtk.Label(label="Mercury Assistant", xalign=0); t.get_style_context().add_class("assist-title"); top.pack_start(t, True, True, 0)
        x = icon_button("close", "Close (Esc)", self.close, 14); x.set_image(icon("close", 14, "#ffffff")); top.pack_end(x, False, False, 0)

        page = Gtk.Box(spacing=8, homogeneous=True); col.pack_start(page, False, False, 0)
        for name, style in (("Summarize page", ""), ("Key points", "key-points")):
            page.pack_start(self._button(name, lambda s=style, n=name: self.page_task(n, {"task": "summarize", "style": s})), True, True, 0)

        self.writing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); self.writing.get_style_context().add_class("assist-tile"); col.pack_start(self.writing, False, False, 0)
        self.quote = Gtk.Label(xalign=0, wrap=True, max_width_chars=40, lines=2, ellipsize=Pango.EllipsizeMode.END); self.quote.get_style_context().add_class("assist-dim")
        self.writing.pack_start(self.quote, False, False, 0)
        g = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True); self.writing.pack_start(g, False, False, 0)
        for i, (name, kind, style) in enumerate(WRITE_TOOLS):
            g.attach(self._button(name, lambda k=kind, s=style, n=name: self.write(n, k, s)), i % 3, i // 3, 1, 1)
        self.change = Gtk.Entry(placeholder_text="Describe a change or ask about it")
        self.change.connect("activate", lambda e: self._typed(e, self.write_typed)); self.writing.pack_start(self.change, False, False, 0)

        self.scroll = Gtk.ScrolledWindow(); self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC); col.pack_start(self.scroll, True, True, 0)
        self.log = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10); self.scroll.add(self.log)
        self.ask = Gtk.Entry(placeholder_text="Ask about this page"); self.ask.connect("activate", lambda e: self._typed(e, self.question)); col.pack_start(self.ask, False, False, 0)
        self.who = Gtk.Label(xalign=0, wrap=True, max_width_chars=48); self.who.get_style_context().add_class("assist-dim"); col.pack_start(self.who, False, False, 0)
        self.connect("enter-notify-event", lambda *_: (self.look(), False)[1])   # what is selected may have changed since the panel opened
        col.show_all(); self.writing.hide()

    def _button(self, label, fn, main=False):
        b = Gtk.Button(label=label); b.set_focus_on_click(False); b.connect("clicked", lambda *_: fn())
        if main: b.get_style_context().add_class("main")
        return b

    def _typed(self, e, fn):
        t = e.get_text().strip()
        if t: e.set_text(""); fn(t)

    # ---- open and close
    def allowed(self):
        return self.app.prefs["assistant"] and assist_available() and not self.win.tor and self.win.lockdown is None

    def open(self, then=None):
        if not self.allowed(): return
        self.show(); self.render(); self.look(then)
        threading.Thread(target=self._health, daemon=True).start()
        ev = Gtk.get_current_event()
        if then is None and ev and ev.type == Gdk.EventType.KEY_PRESS: self.ask.grab_focus()   # opened by mouse, the field keeps its hint

    def close(self):
        self.hide(); self.win.current and self.win.current.view.grab_focus()

    def toggle(self): self.close() if self.get_visible() else self.open()

    def _health(self):
        try:
            c = http.client.HTTPConnection("127.0.0.1", ASSIST_PORT, timeout=4); c.request("GET", "/health"); a = json.loads(c.getresponse().read()).get("answers"); c.close()
            t = "Answered on this computer. Nothing you ask leaves it." if a == "mercury" else f"Answers come from {({'claude': 'Claude', 'gpt': 'GPT'}).get(a, a)}. The text you ask about is sent to it."
        except (OSError, ValueError, AttributeError, http.client.HTTPException): t = "Mercury Assistant isn't running. It starts when you sign in to Mercury."
        GLib.idle_add(lambda: (self.who.set_text(t), False)[1])

    # ---- what is selected
    def readable(self):
        return (self.win.current.view.get_uri() or "").startswith(("http://", "https://", "file://"))   # not Quicksilver's own pages (saved passwords) or extensions' (vaults)

    def look(self, then=None):
        tab = self.win.current

        def got(r, err):
            if tab is not self.win.current: return
            self.picked = r and {**r, "tab": tab}
            self.quote.set_text(" ".join(r["text"].split())[:300] if r else ""); self.writing.set_visible(bool(r))
            then and then()
        if self.readable(): self.app.ext.js(tab.view, ASSIST_GRAB_JS, "qsassist", got)
        else: got(None, None)

    # ---- requests
    def write(self, name, kind, style):
        p = self.picked
        if not p: self.say(name, "Select some text on the page first."); return
        self.run(name, {"task": kind, "style": style}, p["text"], p)

    def write_typed(self, t):
        p = self.picked
        if not p: return
        if t.endswith("?"): self.run(t, {"task": "ask", "question": t}, p["text"], p)
        else: self.run(t, {"task": "rewrite", "style": t + ". Reply with the changed text only."}, p["text"], p)

    def page_task(self, name, req):
        tab = self.win.current
        if not self.readable(): self.say(name, "Mercury Assistant can't read this page."); return

        def got(r, err):
            if not r or not r["text"]: self.say(name, "There's no text to read on this page.", tab); return
            u = urllib.parse.urlsplit(tab.view.get_uri() or "")   # the address without its query, which can hold private tokens
            self.run(name, {**req, "title": r["title"], "url": f"{u.scheme}://{u.hostname or ''}{u.path}"}, r["text"], None, tab)
        self.app.ext.js(tab.view, self.app.readability_js + ASSIST_PAGE_JS, "qsassist", got)

    def question(self, q):
        before = next((m for m in reversed(self.win.current.assist) if m.get("done") and m["req"]["task"] == "ask" and not m["pick"]), None)
        full = f"{q}\n(The question before this was: {before['name'][:300]}\nIts answer was: {before['text'][:900]})" if before else q
        self.page_task(q, {"task": "ask", "question": full})

    def say(self, name, text, tab=None):
        tab = tab or self.win.current
        tab.assist.append({"name": name, "text": "", "error": text, "note": "", "req": {"task": ""}, "pick": None}); self.render(tab)

    def run(self, name, req, text, pick, tab=None):
        tab = tab or (pick and pick["tab"]) or self.win.current
        m = {"name": name, "text": "", "error": "", "note": "Thinking…", "req": req, "pick": pick, "src": text, "tail": ""}
        whole = True
        if req["task"] == "ask": parts = [assist_pick(text, req["question"])]
        elif req["task"] == "summarize": parts, whole = assist_parts(text)
        else: parts, whole = [text[:ASSIST_LIMIT]], len(text) <= ASSIST_LIMIT
        if not whole: m["tail"] = "Only the first part of this text was read, because it is very long."
        m["whole"] = whole

        def note(t): m["note"] = t or "Thinking…"; self.paint(m)
        def got(w): m["text"] += w; self.paint(m)
        def done(err): m["text"] = re.sub(r"\A\s*```\w*\n(.*?)\n?```\s*\Z", r"\1", m["text"], flags=re.S); m["call"] = None; m["done"] = not err; m["error"] = err or ("" if m["text"].strip() else "Mercury Assistant had no answer."); self.render(tab)
        tab.assist.append(m); del tab.assist[:-30]
        m["call"] = AssistCall(dict(req), parts, note, got, done)
        self.render(tab)

    def stop(self, m):
        if m.get("call"): m["call"].stop(); m["call"] = None; m["done"] = False; m["error"] = "" if m["text"] else "Stopped."; self.render()

    def again(self, m): self.run(m["name"], m["req"], m["src"], m["pick"])

    def replace(self, m, b):
        tab = m["pick"]["tab"]

        def got(r, err):
            why = {"gone": "That text is no longer on the page. Copy the result instead.", "changed": "That text has changed since. Copy the result instead."}.get(r, "The page didn't accept the text. Copy the result instead.")
            if r == "ok": m["tail"] = "Replaced. Ctrl+Z puts your text back."; m["used"] = True; tab.view.grab_focus()
            else: m["tail"] = why
            self.render(tab)
        self.app.ext.js(tab.view, ASSIST_REPLACE_JS.replace("[ID]", f"[{int(m['pick']['id'])}]").replace("TEXT", json.dumps(m["text"].strip())), "qsassist", got)

    # ---- drawing
    def paint(self, m):
        l = self.labels.get(id(m))
        if not l: return
        a = self.scroll.get_vadjustment(); end = a.get_value() >= a.get_upper() - a.get_page_size() - 40
        if m["text"]: l.set_markup(assist_markup(m["text"]))
        else: l.set_text(m["note"])
        if end: self.to_end()

    def to_end(self): GLib.timeout_add(30, lambda: (self.scroll.get_vadjustment().set_value(1e9), False)[1])

    def render(self, tab=None):
        if not self.get_visible() or (tab and tab is not self.win.current): return
        for c in self.log.get_children(): self.log.remove(c)
        self.labels = {}
        for m in self.win.current.assist:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); box.get_style_context().add_class("assist-tile")
            n = Gtk.Label(label=m["name"], xalign=0, wrap=True, max_width_chars=40); n.get_style_context().add_class("assist-name"); box.pack_start(n, False, False, 0)
            if m["text"] or m.get("call"):
                l = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=40, selectable=True); l.set_can_focus(False); box.pack_start(l, False, False, 0); self.labels[id(m)] = l; self.paint(m)
            for t in (m["error"], m.get("tail") if not m.get("call") else ""):
                if t: w = Gtk.Label(label=t, xalign=0, wrap=True, max_width_chars=40); w.get_style_context().add_class("assist-dim"); box.pack_start(w, False, False, 0)
            row = Gtk.Box(spacing=6, homogeneous=True)
            if m.get("call"): row.pack_start(self._button("Stop", lambda m=m: self.stop(m)), False, True, 0)
            elif m["text"]:
                p = m["pick"]
                if m.get("done") and p and p["edit"] and m["whole"] and m["req"]["task"] != "ask" and not m.get("used"):
                    b = self._button("Replace", lambda m=m: self.replace(m, None), True); row.pack_start(b, True, True, 0)
                row.pack_start(self._button("Copy", lambda m=m: Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(m["text"].strip(), -1)), True, True, 0)
            if not m.get("call") and m.get("src"): row.pack_start(self._button("Try again", lambda m=m: self.again(m)), True, True, 0)
            if row.get_children(): box.pack_start(row, False, False, 0)
            self.log.pack_start(box, False, False, 0)
        self.log.show_all(); self.to_end()

    # ---- right-click menu
    def menu(self, view, menu, ev, hit):
        if not self.allowed() or not self.readable(): return False
        sel, edit = hit.context_is_selection(), hit.context_is_editable()

        def add(where, label, fn):
            a = Gio.SimpleAction.new("assist-" + re.sub(r"\W", "", label), None); a.connect("activate", lambda *_: fn()); where.append(WebKit2.ContextMenuItem.new_from_gaction(a, label, None))
        if sel or edit:
            sub = WebKit2.ContextMenu()
            for name, kind, style in WRITE_TOOLS: add(sub, name, lambda n=name, k=kind, s=style: self.open(lambda: self.write(n, k, s)))
            add(sub, "Describe a change…", lambda: self.open(lambda: self.change.grab_focus()))
            menu.append(WebKit2.ContextMenuItem.new_separator()); menu.append(WebKit2.ContextMenuItem.new_with_submenu("Writing Tools", sub))
        elif not (hit.context_is_link() or hit.context_is_image() or hit.context_is_media()):
            menu.append(WebKit2.ContextMenuItem.new_separator())
            add(menu, "Summarize Page", lambda: self.open(lambda: self.page_task("Summarize page", {"task": "summarize", "style": ""})))
            add(menu, "Ask About This Page…", lambda: self.open(self.ask.grab_focus))
        return False


class BrowserWindow(Gtk.ApplicationWindow):
    def __init__(self, app, private=False, tor=False):
        super().__init__(application=app, title="Quicksilver")
        self.app, self.private, self.tor = app, private or tor, tor
        self.assist = AssistPanel(self)
        self.tabs, self.closed, self.infobars = [], [], {}
        self.current = None
        self.context = app.tor_context() if tor else app.private_context() if private else app.context
        self.set_default_size(1360, 860)
        self.set_icon_name(DESKTOP_ID)
        self.get_style_context().add_class("qs-window")
        if self.private:
            self.get_style_context().add_class("private")
        if tor:
            self.get_style_context().add_class("tor")
        if os.environ.get("QS_TEST_MONITOR"):  # automated runs: keep test windows off the main screen
            self.fullscreen_on_monitor(self.get_screen(), int(os.environ["QS_TEST_MONITOR"]))
        self._build()
        self._shortcuts()
        self.connect("delete-event", self._on_delete)
        self.connect("map-event", lambda *_: setattr(app, "first_paint", getattr(app, "first_paint", None) or time.monotonic()))

    # ---- layout: toolbar (header bar) / [ tab sidebar | content ]
    def _build(self):
        hb = Gtk.HeaderBar(show_close_button=False)
        self.headerbar = hb
        hb.get_style_context().add_class("toolbar")
        self.set_titlebar(hb)

        btn = icon_button
        self.b_sidebar = btn("sidebar", "Collapse tab sidebar", self.toggle_sidebar)
        self.b_new = btn("plus", "New tab (Ctrl+T)", lambda: self.open_tab(HOME_URL))
        self.b_reload = btn("reload", "Reload (Ctrl+R)", self.reload_or_stop)
        self.b_back = btn("back", "Back (Alt+Left)", lambda: self.current.view.go_back())
        self.b_fwd = btn("forward", "Forward (Alt+Right)", lambda: self.current.view.go_forward())
        self.b_home = btn("home", "Home (Alt+Home)", self.go_home)
        for b in (self.b_sidebar, self.b_new, self.b_reload, self.b_back, self.b_fwd, self.b_home):
            hb.pack_start(b)
        self.b_back.connect("button-press-event", lambda w, e: self.history_menu(w, e, back=True))
        self.b_fwd.connect("button-press-event", lambda w, e: self.history_menu(w, e, back=False))

        self.url = Gtk.Entry()
        self.url.set_hexpand(True)
        self.url.set_placeholder_text("Search or enter address")
        self.url.get_style_context().add_class("urlbar")
        self.url.connect("activate", lambda e: self.navigate(e.get_text()))
        self.url.connect("icon-press", lambda *a: self.site_info())
        self.url.connect("focus-in-event", lambda *_: GLib.idle_add(lambda: (self.url.select_region(0, -1), False)[1]))
        self._setup_completion()
        self.star = btn("star", "Bookmark this page (Ctrl+D)", self.bookmark_page)
        url_box = Gtk.Box(spacing=4)
        url_box.pack_start(self.url, True, True, 0)
        url_box.pack_start(self.star, False, False, 0)
        url_box.set_size_request(320, -1)
        hb.set_custom_title(url_box); self.hb, self.url_box = hb, url_box
        url_box.set_hexpand(True)

        self.b_menu = Gtk.MenuButton()
        self.b_menu.set_focus_on_click(False)
        self.b_menu.add(icon("menu"))
        self.b_menu.set_relief(Gtk.ReliefStyle.NONE)
        self.b_menu.set_tooltip_text("Menu")
        self.b_menu.set_popup(self._main_menu())
        wc = Gtk.Box(spacing=2)
        wc.get_style_context().add_class("wincontrols")
        self.b_max = btn("win-max", "Maximize", lambda: self.unmaximize() if self.is_maximized() else self.maximize(), 14)
        for b in (btn("win-min", "Minimize", self.iconify, 14), self.b_max, btn("win-close", "Close window", self.close, 14)):
            wc.pack_start(b, False, False, 0)
        wc.get_children()[-1].get_style_context().add_class("win-close")
        self.connect("window-state-event", lambda *_: set_icon(self.b_max.get_image(), "win-restore" if self.is_maximized() else "win-max", 14))
        hb.pack_end(wc)
        hb.pack_end(self.b_menu)
        hb.pack_end(btn("settings", "Settings (Ctrl+,)", lambda: self.open_tab("quicksilver://app/settings/settings.html")))
        self.b_assist = btn("assistant", "Mercury Assistant (Alt+Shift+A)", self.assist_toggle)
        self.b_assist.set_no_show_all(True); self.b_assist.set_visible(self.assist.allowed())
        hb.pack_end(self.b_assist)
        hb.pack_end(self.app.ext.toolbar(self))
        self.b_dl = btn("download", "Downloads (Ctrl+J)", self.show_downloads)
        self.b_dl.set_no_show_all(True)
        hb.pack_end(self.b_dl)

        # sidebar
        self.list = Gtk.ListBox()
        self.list.get_style_context().add_class("tabs")
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.set_can_focus(False)
        self.list.connect("row-selected", lambda lb, row: row and self.select_tab(row.tab))
        sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sc.add(self.list)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.get_style_context().add_class("sidebar")
        side.pack_start(sc, True, True, 0)
        newrow = Gtk.Button(label="  New Tab")
        newrow.set_image(icon("plus", 14))
        newrow.set_always_show_image(True)
        newrow.set_relief(Gtk.ReliefStyle.NONE)
        newrow.set_focus_on_click(False)
        newrow.get_style_context().add_class("newtab-row")
        newrow.connect("clicked", lambda *_: self.open_tab(HOME_URL))
        self.newrow = newrow
        self.b_collapse = icon_button("collapse", "Collapse sidebar", self.toggle_sidebar, 14)
        self.b_collapse.get_style_context().add_class("collapse-btn")
        foot = Gtk.Box(spacing=2)
        foot.get_style_context().add_class("sidebar-foot")
        foot.pack_start(newrow, True, True, 0)
        foot.pack_start(self.b_collapse, False, False, 0)
        side.pack_start(foot, False, False, 0)
        self.sidebar = side

        # content: infobar + find bar over a stack of web views
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_transition_duration(140)
        self.progress = Gtk.ProgressBar()
        self.progress.get_style_context().add_class("loadbar")
        self.progress.set_no_show_all(True)
        self.info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.find = self._find_bar()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.pack_start(self.progress, False, False, 0)
        content.pack_start(self.info_box, False, False, 0)
        content.pack_start(self.find, False, False, 0)
        overlay = Gtk.Overlay()
        overlay.add(self.stack)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("status")
        self.status.set_halign(Gtk.Align.START)
        self.status.set_valign(Gtk.Align.END)
        self.status.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.status.set_max_width_chars(80)
        self.status.set_no_show_all(True)
        overlay.add_overlay(self.status)
        overlay.set_overlay_pass_through(self.status, True)
        overlay.add_overlay(self.assist)
        content.pack_start(overlay, True, True, 0)

        self.paned = Gtk.Paned()
        self.paned.pack1(side, False, False)
        self.paned.pack2(content, True, False)
        self.paned.set_position(self.app.prefs["sidebar_width"])
        self.paned.connect("notify::position", self._sidebar_resized)
        self.add(self.paned)
        if self.app.prefs["sidebar_collapsed"]:
            self.toggle_sidebar(save=False)
        self.show_all()
        self._downloads_changed()

    def _sidebar_resized(self, *_):
        pos = self.paned.get_position()
        if not self.get_style_context().has_class("collapsed") and pos > 120:
            self.app.set_pref_quiet("sidebar_width", pos)

    def app_mode(self, name):
        """A web app in a window of its own: no tabs, address bar or browser buttons, just the page and window controls."""
        self.app_name = name; self.set_title(name); self.get_style_context().add_class("app-window")
        for w in (self.sidebar, self.url_box, self.b_sidebar, self.b_new, self.b_back, self.b_fwd, self.b_home, self.b_menu, self.b_reload):
            w.set_no_show_all(True); w.hide()
        for w in self.hb.get_children():
            if w.get_style_context().has_class("wincontrols") is False and w not in (self.b_dl,): w.set_no_show_all(True); w.hide()
        t = Gtk.Label(label=name); t.get_style_context().add_class("app-title"); self.hb.set_custom_title(t); t.show()
        self.set_default_size(1280, 820)

    def toggle_sidebar(self, save=True):
        ctx = self.get_style_context()
        collapsed = not ctx.has_class("collapsed")
        (ctx.add_class if collapsed else ctx.remove_class)("collapsed")
        for t in self.tabs:
            t.title.set_visible(not collapsed)
            t.close_btn.set_visible(not collapsed and not t.pinned)
        self.paned.set_position(52 if collapsed else self.app.prefs["sidebar_width"])
        self.b_sidebar.set_tooltip_text("Expand tab sidebar" if collapsed else "Collapse tab sidebar")
        self.b_collapse.set_tooltip_text("Expand sidebar" if collapsed else "Collapse sidebar")
        set_icon(self.b_collapse.get_image(), "expand" if collapsed else "collapse", 14)
        self.newrow.set_label("" if collapsed else "  New Tab")
        if save:
            self.app.set_pref_quiet("sidebar_collapsed", collapsed)

    def _main_menu(self):
        m = Gtk.Menu()
        items = [("New Window", "Ctrl+N", lambda: self.app.new_window()), ("New Private Window", "Ctrl+Shift+P", lambda: self.app.new_window(private=True)),
                 ("New Private Window with Tor", "Alt+Shift+N", lambda: self.app.new_window(tor=True)), None,
                 ("Set up Quicksilver…", "", lambda: self.open_tab(WELCOME_URL)),
                 ("Extensions", "Ctrl+Shift+E", lambda: self.open_tab("quicksilver://app/extensions/extensions.html")),
                 ("Discover Websites", "Alt+Shift+D", lambda: self.open_tab("quicksilver://app/directory/directory.html")),
                 ("History", "Ctrl+H", lambda: self.open_tab("quicksilver://app/settings/settings.html#history")),
                 ("Downloads", "Ctrl+J", lambda: self.open_tab("quicksilver://app/settings/settings.html#downloads")),
                 ("Passwords", "", lambda: self.open_tab("quicksilver://app/settings/settings.html#passwords")),
                 ("Recently Closed Tabs", "", self.recently_closed_menu), None,
                 ("Find in Page…", "Ctrl+F", self.show_find), ("Reader View", "F9", self.reader_view),
                 *([("Mercury Assistant", "Alt+Shift+A", self.assist_toggle)] if assist_available() and not self.tor else []),
                 ("Zoom In", "Ctrl++", lambda: self.zoom(0.1)), ("Zoom Out", "Ctrl+-", lambda: self.zoom(-0.1)), ("Reset Zoom", "Ctrl+0", lambda: self.zoom(0)), None,
                 ("Print…", "Ctrl+P", self.print_page), ("Save Page As…", "Ctrl+S", self.save_page), ("View Page Source", "Ctrl+U", self.view_source),
                 ("Take Screenshot of Page", "Ctrl+Shift+S", self.screenshot), ("Developer Tools", "F12", self.devtools), None,
                 ("Settings", "Ctrl+,", lambda: self.open_tab("quicksilver://app/settings/settings.html")),
                 ("Check for Updates", "", lambda: self.app.check_updates(True)), ("About Quicksilver", "", lambda: self.open_tab("quicksilver://app/settings/settings.html#about")), ("Quit", "Ctrl+Q", self.app.quit_all)]
        for it in items:
            if it is None:
                m.append(Gtk.SeparatorMenuItem())
                continue
            label, accel, cb = it
            mi = Gtk.MenuItem()
            box = Gtk.Box(spacing=24)
            box.pack_start(Gtk.Label(label=label, xalign=0), True, True, 0)
            a = Gtk.Label(label=accel)
            a.get_style_context().add_class("dim-label")
            box.pack_end(a, False, False, 0)
            mi.add(box)
            mi.connect("activate", lambda _w, cb=cb: cb())
            m.append(mi)
        m.show_all()
        return m

    RESERVED_KEYS = None
    lockdown = None   # the tab running a Cinnabar test in Mercury Lockdown

    def set_lockdown(self, tab):
        """Mercury Lockdown for Cinnabar tests: full screen, kept on top, no browser shortcuts, no leaving the page,
        no closing the window, until the test is handed in. Leaving focus is still possible (the OS owns Alt+Tab); the test page records it."""
        self.lockdown = tab
        if tab: self.assist.hide()
        flag = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"), "mercury-lockdown")   # Mercury's desktop pauses its own shortcuts while this exists
        try:
            if tab: open(flag, "w").write(str(os.getpid()))
            elif os.path.exists(flag): os.unlink(flag)
        except OSError: pass
        if tab:
            self.select_tab(tab)
            self.fullscreen(); self.set_chrome_visible(False); self.set_keep_above(True)
        else:
            self.set_keep_above(False); self.unfullscreen(); self.set_chrome_visible(True)

    def do_key_press_event(self, ev):
        """GTK's default runs window shortcuts before the focused widget, which stole Escape, Ctrl+F, Ctrl+S…
        from web pages. Here the focused page/entry sees the key first; WebKit re-sends keys the page didn't
        handle, and only then do Quicksilver's shortcuts run. Tab/window shortcuts stay reserved, as in Chrome."""
        C, S = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
        if BrowserWindow.RESERVED_KEYS is None:
            BrowserWindow.RESERVED_KEYS = {(Gdk.keyval_from_name(k), m) for k, m in [
                ("t", C), ("w", C), ("n", C), ("q", C), ("Tab", C), ("ISO_Left_Tab", C | S), ("Page_Up", C), ("Page_Down", C),
                ("t", C | S), ("n", C | S), ("p", C | S), ("w", C | S), ("F4", C)]}
        mods = Gdk.ModifierType(ev.state & Gtk.accelerator_get_default_mod_mask())
        if self.lockdown is not None:   # typing and editing only: no tabs, windows, devtools, address bar, reload or full-screen toggle
            k = Gdk.keyval_to_lower(ev.keyval); edit = {Gdk.KEY_c, Gdk.KEY_v, Gdk.KEY_x, Gdk.KEY_a, Gdk.KEY_z, Gdk.KEY_y}
            if (mods & (Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK)) or (mods & Gdk.ModifierType.CONTROL_MASK and k not in edit) or k in (Gdk.KEY_F5, Gdk.KEY_F11, Gdk.KEY_F12):
                return True
            return Gtk.ApplicationWindow.do_key_press_event(self, ev)
        combo = (Gdk.keyval_to_lower(ev.keyval), Gdk.ModifierType(mods)) if ev.keyval != Gdk.KEY_ISO_Left_Tab else (ev.keyval, mods)
        focus = self.get_focus()
        if combo in BrowserWindow.RESERVED_KEYS or not isinstance(focus, (WebKit2.WebView, Gtk.Entry)):
            return Gtk.ApplicationWindow.do_key_press_event(self, ev)
        if self.propagate_key_event(ev):
            return True
        return self.activate_key(ev)

    def _shortcuts(self):
        acc = Gtk.AccelGroup()
        self.add_accel_group(acc)
        C, S, A = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.MOD1_MASK
        keys = [("t", C, lambda: self.open_tab(HOME_URL)), ("w", C, lambda: self.close_tab(self.current)), ("T", C | S, self.reopen_closed),
                ("n", C, lambda: self.app.new_window()), ("P", C | S, lambda: self.app.new_window(private=True)), ("N", A | S, lambda: self.app.new_window(tor=True)), ("l", C, self.focus_url),
                ("F6", 0, self.focus_url), ("r", C, lambda: self.current.view.reload()), ("F5", 0, lambda: self.current.view.reload()),
                ("R", C | S, lambda: self.current.view.reload_bypass_cache()), ("Left", A, lambda: self.current.view.go_back()),
                ("Right", A, lambda: self.current.view.go_forward()), ("Home", A, self.go_home), ("d", C, self.bookmark_page),
                ("f", C, self.show_find), ("g", C, lambda: self.find_step(1)), ("G", C | S, lambda: self.find_step(-1)),
                ("p", C, self.print_page), ("s", C, self.save_page), ("u", C, self.view_source), ("F12", 0, self.devtools),
                ("I", C | S, self.devtools), ("F11", 0, self.toggle_fullscreen), ("plus", C, lambda: self.zoom(0.1)), ("equal", C, lambda: self.zoom(0.1)),
                ("minus", C, lambda: self.zoom(-0.1)), ("0", C, lambda: self.zoom(0)), ("Tab", C, lambda: self.cycle(1)),
                ("ISO_Left_Tab", C | S, lambda: self.cycle(-1)), ("Page_Down", C, lambda: self.cycle(1)), ("Page_Up", C, lambda: self.cycle(-1)),
                ("A", C | S, self.tab_search), ("h", C, lambda: self.open_tab("quicksilver://app/settings/settings.html#history")),
                ("j", C, lambda: self.open_tab("quicksilver://app/settings/settings.html#downloads")),
                ("comma", C, lambda: self.open_tab("quicksilver://app/settings/settings.html")), ("F9", 0, self.reader_view), ("A", A | S, self.assist_toggle),
                ("D", A | S, lambda: self.open_tab("quicksilver://app/directory/directory.html")), ("C", A | S, lambda: self.open_tab(CINNABAR_URL)), ("E", C | S, lambda: self.open_tab("quicksilver://app/extensions/extensions.html")), ("m", C, lambda: self.current.toggle_mute()),
                ("q", C, self.app.quit_all), ("Escape", 0, self.escape), ("S", C | S, self.screenshot)]
        keys += [(str(i), C, (lambda i=i: self.select_index(i - 1 if i < 9 else -1))) for i in range(1, 10)]
        for key, mod, cb in keys:
            acc.connect(Gdk.keyval_from_name(key), mod, Gtk.AccelFlags.VISIBLE, lambda *_a, cb=cb: (cb(), True)[1])

    # ---- tabs
    def show_tor_status(self):
        self.headerbar.set_subtitle(self.app.tor.status or None)

    def new_view(self):
        ucm = WebKit2.UserContentManager()
        if self.tor:
            return WebKit2.WebView(web_context=self.context, user_content_manager=ucm, settings=self.app.tor_settings())
        if self.app.block_filter and self.app.prefs["adblock"]:
            ucm.add_filter(self.app.block_filter)
        rel = self.app.pool_peer(self.context)
        if rel is not None:  # lean memory: share a web process with other tabs (each keeps its own content manager)
            view = WebKit2.WebView(related_view=rel, user_content_manager=ucm, settings=self.app.web_settings)
        else:
            view = WebKit2.WebView(web_context=self.context, user_content_manager=ucm, settings=self.app.web_settings)
        self.app.pool_add(self.context, view, rel)
        return view

    def add_tab(self, tab, after=None, select=True):
        idx = self.tabs.index(after) + 1 if after in self.tabs else len(self.tabs)
        while idx < len(self.tabs) and after is not None and self.tabs[idx].pinned and not tab.pinned:
            idx += 1
        self.tabs.insert(idx, tab)
        self.list.insert(tab.row, idx)
        self.stack.add(tab.view)
        tab.view.show()
        if self.get_mapped():
            # A new WebView keeps the main loop busy for ~100 ms (realize, first layout, start of load). Start the
            # slide once that's done — at low priority, after GTK's own layout/redraw — so every frame lands on time.
            GLib.idle_add(lambda: (tab.revealer.set_reveal_child(True), False)[1], priority=GLib.PRIORITY_LOW)
        else:  # restoring a session: no animation
            tab.revealer.set_transition_duration(0); tab.revealer.set_reveal_child(True); tab.revealer.set_transition_duration(160)
        if self.get_style_context().has_class("collapsed"):
            tab.title.hide(); tab.close_btn.hide()
        if select or self.current is None:
            self.select_tab(tab)
        self.app.save_session_soon()
        return tab

    def open_tab(self, url, after=None, select=True):
        return self.add_tab(Tab(self, url=url), after=after or self.current, select=select)

    def select_tab(self, tab):
        if tab is None or tab not in self.tabs:
            return
        self.current = tab
        tab.last_active = time.monotonic()
        if self.list.get_selected_row() is not tab.row:
            self.list.select_row(tab.row)
        tab.ensure_loaded()
        self.stack.set_visible_child(tab.view)
        self.hide_find()
        self.tab_updated(tab)
        self.app.safe(lambda: self.app.ext.tab_event("activated", tab))
        self._show_infobar(tab)
        if self.assist.get_visible(): self.assist.render(); self.assist.look()
        if not (tab.view.get_uri() or "").startswith(HOME_URL) and tab.view.get_uri():
            tab.view.grab_focus()
        else:
            GLib.idle_add(lambda: (self.focus_url(), False)[1])

    def close_tab(self, tab):
        if tab is None or tab not in self.tabs:
            return
        if tab.uri and not self.private:
            self.closed.append((tab.uri, tab.title.get_text(), self.tabs.index(tab)))
            del self.closed[:-25]
        i = self.tabs.index(tab)
        self.tabs.remove(tab)
        row = tab.row
        row.set_sensitive(False)
        tab.revealer.set_reveal_child(False)   # fold the row away, then drop it
        GLib.timeout_add(170, lambda: (row.get_parent() and row.get_parent().remove(row), False)[1])
        self.stack.remove(tab.view)
        self.infobars.pop(tab, None)
        for m in tab.assist: m.get("call") and m["call"].stop()
        self.app.safe(lambda: (self.app.ext.tab_event("removed", tab), self.app.ext.view_gone(tab.view)))
        GLib.timeout_add(220, lambda: (tab.view.destroy(), False)[1])  # after the fold animation, not during it
        if not self.tabs:
            if self.app.prefs.get("close_window_with_last_tab", False):
                self.destroy(); return
            self.open_tab(HOME_URL)
        elif tab is self.current:
            self.select_tab(self.tabs[min(i, len(self.tabs) - 1)])
        self.app.save_session_soon()

    def reopen_closed(self):
        if self.closed:
            url, title, idx = self.closed.pop()
            t = Tab(self, url=url)
            self.add_tab(t, after=self.tabs[idx - 1] if 0 < idx <= len(self.tabs) else None)

    def recently_closed_menu(self):
        m = Gtk.Menu()
        if not self.closed:
            mi = Gtk.MenuItem(label="No recently closed tabs"); mi.set_sensitive(False); m.append(mi)
        for i, (url, title, _) in enumerate(reversed(self.closed)):
            mi = Gtk.MenuItem(label=(title or url)[:70])
            mi.connect("activate", lambda _w, url=url, i=i: (self.closed.pop(len(self.closed) - 1 - i), self.open_tab(url)))
            m.append(mi)
        m.show_all()
        m.popup_at_widget(self.b_menu, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, None)

    def move_tab(self, tab, index):
        self.tabs.remove(tab)
        self.tabs.insert(index, tab)
        self.list.remove(tab.row)
        self.list.insert(tab.row, index)
        self.list.select_row(self.current.row)
        self.app.save_session_soon()

    def sort_tabs(self):
        order = [t for t in self.tabs if t.pinned] + [t for t in self.tabs if not t.pinned]
        for i, t in enumerate(order):
            if self.tabs[i] is not t:
                self.move_tab(t, i)

    def cycle(self, d):
        if self.tabs:
            self.select_tab(self.tabs[(self.tabs.index(self.current) + d) % len(self.tabs)])

    def select_index(self, i):
        if self.tabs:
            self.select_tab(self.tabs[i] if -len(self.tabs) <= i < len(self.tabs) else self.tabs[-1])

    def tab_menu(self, tab, ev):
        m = Gtk.Menu()
        groups = sorted({t.group for t in self.app.all_tabs() if t.group})
        items = [("Reload", lambda: tab.view.reload()), ("Duplicate", lambda: self.open_tab(tab.uri, after=tab)),
                 ("Unpin" if tab.pinned else "Pin", lambda: tab.set_pinned(not tab.pinned)),
                 ("Unmute" if tab.view.get_is_muted() else "Mute", tab.toggle_mute), None,
                 ("Add to New Group…", lambda: self.group_dialog(tab))]
        items += [(f"Move to Group “{g}”", lambda g=g: self.set_group(tab, g)) for g in groups if g != tab.group]
        if tab.group:
            items.append(("Remove from Group", lambda: self.set_group(tab, "")))
        items += [None, ("Move to New Window", lambda: self.app.move_to_new_window(tab)),
                  ("Close Other Tabs", lambda: [self.close_tab(t) for t in list(self.tabs) if t is not tab and not t.pinned]),
                  ("Close Tabs to the Right", lambda: [self.close_tab(t) for t in self.tabs[self.tabs.index(tab) + 1:] if not t.pinned]),
                  ("Close Tab", lambda: self.close_tab(tab)), ("Reopen Closed Tab", self.reopen_closed)]
        for it in items:
            if it is None:
                m.append(Gtk.SeparatorMenuItem()); continue
            mi = Gtk.MenuItem(label=it[0])
            mi.connect("activate", lambda _w, cb=it[1]: cb())
            m.append(mi)
        m.show_all()
        m.popup_at_pointer(ev)

    def group_dialog(self, tab):
        d = Gtk.Dialog(title="New tab group", transient_for=self, modal=True)
        d.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Create", Gtk.ResponseType.OK)
        e = Gtk.Entry(placeholder_text="Group name", activates_default=True)
        d.set_default_response(Gtk.ResponseType.OK)
        d.get_content_area().set_border_width(12)
        d.get_content_area().add(e)
        d.show_all()
        if d.run() == Gtk.ResponseType.OK and e.get_text().strip():
            self.set_group(tab, e.get_text().strip())
        d.destroy()

    def set_group(self, tab, group):
        tab.group = group
        members = [t for t in self.tabs if t.group == group and t is not tab]
        if group and members:
            self.move_tab(tab, self.tabs.index(members[-1]) + (0 if self.tabs.index(tab) <= self.tabs.index(members[-1]) else 1))
        self.refresh_groups()
        self.app.save_session_soon()

    def refresh_groups(self):
        self.list.set_header_func(self._group_header, None)
        self.list.invalidate_headers()

    def _group_header(self, row, before, *_):
        g = row.tab.group
        for t in self.tabs:
            t.row.set_visible(not (t.group and t.group in self.app.collapsed_groups and t is not self.current))
        if g and (before is None or before.tab.group != g):
            b = Gtk.Button(label=("▸ " if g in self.app.collapsed_groups else "▾ ") + g)
            b.set_focus_on_click(False)
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.get_style_context().add_class("group-header")
            b.connect("clicked", lambda *_: (self.app.collapsed_groups.symmetric_difference_update({g}), self.refresh_groups()))
            b.show()
            row.set_header(b)
        else:
            row.set_header(None)

    def tab_search(self):
        d = Gtk.Dialog(title="Search tabs", transient_for=self, modal=True)
        d.set_default_size(520, 420)
        e = Gtk.SearchEntry(placeholder_text="Type to filter open tabs")
        lb = Gtk.ListBox()
        rows = []
        for t in self.app.all_tabs():
            r = Gtk.ListBoxRow()
            lab = Gtk.Label(label=f"{t.title.get_text()}\n<small>{GLib.markup_escape_text(display_url(t.uri))}</small>", xalign=0, use_markup=False)
            lab.set_markup(f"{GLib.markup_escape_text(t.title.get_text())}\n<small>{GLib.markup_escape_text(display_url(t.uri) or 'New Tab')}</small>")
            lab.set_ellipsize(Pango.EllipsizeMode.END)
            r.add(lab); r.tab = t; rows.append(r); lb.add(r)
        lb.set_filter_func(lambda r: e.get_text().lower() in (r.tab.title.get_text() + " " + r.tab.uri).lower())
        e.connect("search-changed", lambda *_: lb.invalidate_filter())

        def pick(r):
            d.destroy()
            r.tab.win.present(); r.tab.win.select_tab(r.tab)
        lb.connect("row-activated", lambda _l, r: pick(r))
        e.connect("activate", lambda *_: next((pick(r) for r in rows if r.get_child_visible() and r.get_mapped()), None))
        sc = Gtk.ScrolledWindow(); sc.add(lb)
        box = d.get_content_area(); box.set_spacing(8); box.set_border_width(10)
        box.pack_start(e, False, False, 0); box.pack_start(sc, True, True, 0)
        d.show_all()
        d.connect("response", lambda *_: d.destroy())

    # ---- toolbar state
    def tab_updated(self, tab, progress=False):
        if tab is not self.current:
            return
        v = tab.view
        p = v.get_estimated_load_progress()
        loading = v.is_loading()
        self.progress.set_visible(loading and p < 1)
        self.progress.set_fraction(p)
        if progress:
            return
        self.b_back.set_sensitive(v.can_go_back())
        self.b_fwd.set_sensitive(v.can_go_forward())
        set_icon(self.b_reload.get_image(), "stop" if loading else "reload")
        self.b_reload.set_tooltip_text("Stop (Esc)" if loading else "Reload (Ctrl+R)")
        if not self.url.has_focus():
            self.url.set_text(display_url(tab.uri))
        uri = tab.uri
        secure = uri.startswith("https://") and tab.cert is not None
        name = "lock" if secure else ("unlocked" if uri.startswith("http://") else None)
        self.url.set_icon_from_gicon(Gtk.EntryIconPosition.PRIMARY, None)
        if name:
            pb = Gdk.pixbuf_get_from_surface(_icon_surface(name, 14, ICON_COLOR["c"] if secure else "#e0a36b"), 0, 0, 14, 14)
            self.url.set_icon_from_pixbuf(Gtk.EntryIconPosition.PRIMARY, pb)
            self.url.set_icon_tooltip_text(Gtk.EntryIconPosition.PRIMARY, "Connection is secure — click for site information" if secure else "Connection is NOT secure")
        bookmarked = bool(uri.startswith("http") and self.app.store.bm_search(url=uri))
        set_icon(self.star.get_image(), "star-on" if bookmarked else "star", 16, self.app.store.look()[1] if bookmarked else None)
        title = tab.title.get_text()
        if getattr(self, "app_name", None): self.set_title(self.app_name); return
        self.set_title(f"{title} — Quicksilver" + (" (Private)" if self.private else "") if title and title != "New Tab" else "Quicksilver" + (" (Private)" if self.private else ""))

    def reload_or_stop(self):
        v = self.current.view
        v.stop_loading() if v.is_loading() else v.reload()

    def escape(self):
        if self.find.get_search_mode():
            self.hide_find()
        elif self.assist.get_visible():
            self.assist.close()
        elif self.current.view.is_loading():
            self.current.view.stop_loading()
        elif self.url.has_focus():
            self.url.set_text(display_url(self.current.uri)); self.current.view.grab_focus()

    def go_home(self):
        hp = self.app.prefs["homepage"]
        self.current.load(hp or HOME_URL)

    def focus_url(self):
        self.url.grab_focus()
        self.url.select_region(0, -1)

    def navigate(self, text):
        url = to_url(text) or self.app.search_url(text)
        self.current.load(url)
        self.current.view.grab_focus()

    def history_menu(self, button, ev, back):
        if ev.button != 3:
            return False
        lst = self.current.view.get_back_forward_list()
        items = lst.get_back_list_with_limit(15) if back else lst.get_forward_list_with_limit(15)
        if back:
            items = list(reversed(items))
        m = Gtk.Menu()
        for it in items:
            mi = Gtk.MenuItem(label=(it.get_title() or it.get_uri())[:70])
            mi.connect("activate", lambda _w, it=it: self.current.view.go_to_back_forward_list_item(it))
            m.append(mi)
        m.show_all()
        m.popup_at_pointer(ev)
        return True

    # ---- address bar autocomplete (history, bookmarks, search suggestions)
    def _setup_completion(self):
        self.cstore = Gtk.ListStore(str, str, str)  # label, url, kind
        c = Gtk.EntryCompletion(model=self.cstore)
        c.set_match_func(lambda *a: True, None)
        c.set_popup_set_width(True)
        c.set_minimum_key_length(1)
        cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        c.pack_start(cell, True)
        c.add_attribute(cell, "markup", 0)
        c.connect("match-selected", lambda comp, model, it: (self.current.load(model[it][1]), self.current.view.grab_focus(), True)[2])
        self.url.set_completion(c)
        self._sug_seq = 0
        self.url.connect("changed", self._update_completion)

    def _update_completion(self, entry):
        if not entry.has_focus():
            return
        text = entry.get_text().strip()
        self.cstore.clear()
        if not text:
            return
        esc = GLib.markup_escape_text
        url = to_url(text)
        engine = self.app.prefs["engine"]
        if not url:
            self.cstore.append([f"🔍  Search {esc(engine)} for “<b>{esc(text)}</b>”", self.app.search_url(text), "search"])
        if not self.private:
            for title, u in self.app.store.complete(text):
                self.cstore.append([f"{esc(title[:80])}  <span alpha='60%'>{esc(u[:90])}</span>", u, "history"])
        if self.app.prefs["suggestions"] and not url and not self.private:
            self._sug_seq += 1
            seq = self._sug_seq
            self.app.bridge.suggest(engine, text, lambda items: seq == self._sug_seq and [
                self.cstore.append([f"🔍  {esc(s)}", self.app.search_url(s), "suggest"]) for s in items[:5] if s.lower() != text.lower()])

    # ---- infobars (permissions, passwords)
    def ask(self, tab, text, buttons, remember=False, on_dismiss=None):
        bar = Gtk.InfoBar(show_close_button=True)
        bar.get_style_context().add_class("ask")
        lab = Gtk.Label(label=text, xalign=0, wrap=True)
        bar.get_content_area().add(lab)
        chk = Gtk.CheckButton(label="Remember for this site", active=True) if remember else None
        if chk:
            bar.get_content_area().add(chk)
        for i, (label, cb) in enumerate(buttons):
            bar.add_button(label, i)
        done = {"v": False}

        def resp(b, r):
            done["v"] = True
            if 0 <= r < len(buttons):
                buttons[r][1](chk.get_active() if chk else False)
            elif on_dismiss:
                on_dismiss()
            self.infobars.get(tab, []).remove(bar) if bar in self.infobars.get(tab, []) else None
            bar.destroy()
        bar.connect("response", resp)
        bar.show_all()
        self.infobars.setdefault(tab, []).append(bar)
        if tab is self.current:
            self.info_box.pack_start(bar, False, False, 0)

    def _show_infobar(self, tab):
        for c in self.info_box.get_children():
            self.info_box.remove(c)
        for bar in self.infobars.get(tab, []):
            self.info_box.pack_start(bar, False, False, 0)

    def hide_infobar(self, tab):
        for bar in list(self.infobars.get(tab, [])):
            bar.response(Gtk.ResponseType.CLOSE)

    def show_status(self, text):
        self.status.set_text(text or "")
        self.status.set_visible(bool(text))

    # ---- find in page
    def _find_bar(self):
        bar = Gtk.SearchBar()
        box = Gtk.Box(spacing=6)
        self.find_entry = Gtk.SearchEntry(placeholder_text="Find in page")
        self.find_count = Gtk.Label()
        self.find_count.get_style_context().add_class("dim-label")
        prev = icon_button("up", "Previous match", lambda: None, 14)
        nxt = icon_button("down", "Next match", lambda: None, 14)
        prev.connect("clicked", lambda *_: self.find_step(-1))
        nxt.connect("clicked", lambda *_: self.find_step(1))
        self.find_entry.connect("search-changed", lambda *_: self._find())
        self.find_entry.connect("activate", lambda *_: self.find_step(1))
        for w in (self.find_entry, prev, nxt, self.find_count):
            box.pack_start(w, False, False, 0)
        bar.add(box)
        bar.connect_entry(self.find_entry)
        return bar

    def show_find(self):
        self.find.set_search_mode(True)
        self.find_entry.grab_focus()

    def hide_find(self):
        if self.current:
            self.current.view.get_find_controller().search_finish()
        self.find.set_search_mode(False)

    def _find(self):
        fc = self.current.view.get_find_controller()
        text = self.find_entry.get_text()
        if not text:
            fc.search_finish(); self.find_count.set_text(""); return
        opts = WebKit2.FindOptions.CASE_INSENSITIVE | WebKit2.FindOptions.WRAP_AROUND
        if not hasattr(fc, "_qs"):
            fc._qs = True
            fc.connect("counted-matches", lambda _f, n: self.find_count.set_text(f"{n} match{'es' if n != 1 else ''}"))
            fc.connect("failed-to-find-text", lambda *_: self.find_count.set_text("Not found"))
        fc.count_matches(text, opts, 1000)
        fc.search(text, opts, 1000)

    def find_step(self, d):
        if not self.find.get_search_mode():
            return self.show_find()
        fc = self.current.view.get_find_controller()
        fc.search_next() if d > 0 else fc.search_previous()

    # ---- page tools
    def zoom(self, delta):
        v = self.current.view
        z = 1.0 if delta == 0 else max(0.3, min(5.0, round(v.get_zoom_level() + delta, 2)))
        v.set_zoom_level(z)
        host = urllib.parse.urlsplit(v.get_uri() or "").hostname
        if host and not self.private:
            self.app.store.kv_set("zoom:" + host, z) if z != 1.0 else self.app.store.kv_remove("zoom:" + host)
        self.show_status(f"Zoom {round(z * 100)}%")
        GLib.timeout_add(1200, lambda: (self.show_status(""), False)[1])

    def print_page(self):
        WebKit2.PrintOperation.new(self.current.view).run_dialog(self)

    def save_page(self):
        v = self.current.view
        d = Gtk.FileChooserNative.new("Save Page As", self, Gtk.FileChooserAction.SAVE, "Save", "Cancel")
        d.set_current_name(re.sub(r'[\\/:*?"<>|]+', "_", (v.get_title() or "page"))[:80] + ".mhtml")
        d.set_do_overwrite_confirmation(True)
        if d.run() == Gtk.ResponseType.ACCEPT:
            v.save_to_file(d.get_file(), WebKit2.SaveMode.MHTML, None, lambda o, r, *_: o.save_to_file_finish(r), None)

    def view_source(self):
        v = self.current.view
        res = v.get_main_resource()
        uri = v.get_uri() or ""
        if not res or not uri:
            return

        def got(r, result, *_):
            data = r.get_data_finish(result)
            src = bytes(data).decode("utf-8", "replace")
            t = self.open_tab("about:blank", after=self.current)
            t.view.load_html(f"<!doctype html><title>Source of {html.escape(uri)}</title><meta name=color-scheme content='dark light'>"
                             f"<pre style='white-space:pre-wrap;font:12px/1.5 monospace;margin:16px'>{html.escape(src)}</pre>", "about:blank")
        res.get_data(None, got, None)

    def screenshot(self):
        """Full-page PNG of the current page into ~/Pictures/Screenshots."""
        v = self.current.view
        folder = os.path.join(GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or os.path.expanduser("~/Pictures"), "Screenshots")
        os.makedirs(folder, exist_ok=True)
        name = re.sub(r"[^\w.-]+", "_", urllib.parse.urlsplit(v.get_uri() or "").hostname or "page")
        path = os.path.join(folder, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.png")

        def done(o, r, *_):
            try:
                o.get_snapshot_finish(r).write_to_png(path)
                self.show_status(f"Saved {path}")
            except Exception as e:
                self.show_status(f"Screenshot failed: {e}")
            GLib.timeout_add(2500, lambda: (self.show_status(""), False)[1])
        v.get_snapshot(WebKit2.SnapshotRegion.FULL_DOCUMENT, WebKit2.SnapshotOptions.NONE, None, done, None)

    def devtools(self):
        if self.app.prefs["devtools"]:
            self.current.view.get_inspector().show()

    def toggle_fullscreen(self):
        if self.get_window() and self.get_window().get_state() & Gdk.WindowState.FULLSCREEN:
            self.unfullscreen(); self.set_chrome_visible(True)
        else:
            self.fullscreen()

    def set_chrome_visible(self, visible):
        self.sidebar.set_visible(visible)
        self.get_titlebar().set_visible(visible)

    def assist_toggle(self):
        self.assist.toggle()

    def reader_view(self):
        v = self.current.view
        if (v.get_uri() or "").startswith(("quicksilver:", "about:")):
            return
        js = self.app.readability_js + r"""
        ; (() => { try { const a = new Readability(document.cloneNode(true)).parse();
              return a ? JSON.stringify({title: a.title, byline: a.byline, content: a.content, site: a.siteName}) : null; } catch (e) { return null; } })()"""

        def done(o, r, *_):
            try:
                val = o.evaluate_javascript_finish(r)
                art = json.loads(val.to_string()) if val and not val.is_null() and not val.is_undefined() else None
            except Exception:
                art = None
            if not art:
                self.show_status("Reader view isn't available for this page")
                GLib.timeout_add(1800, lambda: (self.show_status(""), False)[1])
                return
            page = (f"<!doctype html><meta charset=utf-8><meta name=color-scheme content='dark light'><title>{html.escape(art['title'] or '')}</title>"
                    "<style>body{max-width:720px;margin:48px auto;padding:0 24px;font:19px/1.65 Georgia,'Noto Serif',serif;background:#0f1412;color:#dde6e1}"
                    "@media(prefers-color-scheme:light){body{background:#f7f4ee;color:#222}}img,video,figure{max-width:100%;height:auto}"
                    "h1{font:600 32px/1.25 system-ui,sans-serif}.by{font:14px system-ui;opacity:.7;margin-bottom:28px}a{color:#8fb39b}</style>"
                    f"<h1>{html.escape(art['title'] or '')}</h1><div class=by>{html.escape(' · '.join(x for x in (art.get('byline'), art.get('site')) if x))}</div>{art['content']}")
            v.load_html(page, v.get_uri())
        v.evaluate_javascript(js, -1, "qsreader", None, None, done, None)

    def bookmark_page(self):
        uri = self.current.uri
        if not uri.startswith("http"):
            return
        existing = self.app.store.bm_search(url=uri)
        if existing:
            for b in existing:
                self.app.store.bm_remove(b["id"])
            self.show_status("Bookmark removed")
        else:
            self.app.store.bm_create("home", self.current.title.get_text() or uri, uri)
            self.show_status("Bookmarked to Quicksilver Home")
        GLib.timeout_add(1500, lambda: (self.show_status(""), False)[1])
        self.app.emit("bookmarks", [])
        self.tab_updated(self.current)

    def site_info(self):
        t = self.current
        uri = t.uri
        host = urllib.parse.urlsplit(uri).hostname or ""
        if not host:
            return
        pop = Gtk.Popover(relative_to=self.url)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=12)
        secure = uri.startswith("https://") and t.cert is not None
        box.pack_start(Gtk.Label(label=f"<b>{GLib.markup_escape_text(host)}</b>", use_markup=True, xalign=0), False, False, 0)
        box.pack_start(Gtk.Label(label="Connection is secure (HTTPS)" if secure else "Connection is not secure", xalign=0), False, False, 0)
        if secure:
            subj = t.cert.get_property("subject-name") if hasattr(t.cert.props, "subject_name") else ""
            issuer = t.cert.get_property("issuer-name") if hasattr(t.cert.props, "issuer_name") else ""
            if subj or issuer:
                l = Gtk.Label(label=f"Certificate: {subj}\nIssued by: {issuer}", xalign=0, wrap=True, max_width_chars=50)
                l.get_style_context().add_class("dim-label")
                box.pack_start(l, False, False, 0)
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(uri))
        rows = self.app.store.db.execute("SELECT type, allow FROM permissions WHERE origin=?", (origin,)).fetchall()
        for r in rows:
            b = Gtk.Box(spacing=8)
            b.pack_start(Gtk.Label(label=f"{r['type'].title()}: {'Allowed' if r['allow'] else 'Blocked'}", xalign=0), True, True, 0)
            x = Gtk.Button(label="Reset")
            x.connect("clicked", lambda _b, typ=r["type"]: (self.app.store.db.execute("DELETE FROM permissions WHERE origin=? AND type=?", (origin, typ)), self.app.store.db.commit(), pop.popdown()))
            b.pack_start(x, False, False, 0)
            box.pack_start(b, False, False, 0)
        clear = Gtk.Button(label="Clear cookies and site data")
        clear.connect("clicked", lambda *_: (self.app.remove_site_data(host, lambda: t.view.reload()), pop.popdown()))
        box.pack_start(clear, False, False, 4)
        pop.add(box)
        pop.show_all()

    # ---- downloads popover
    def show_downloads(self):
        pop = Gtk.Popover(relative_to=self.b_dl)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        box.set_size_request(380, -1)
        for d in self.app.downloads_list()[:8]:
            r = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = os.path.basename(d["path"]) if d["path"] else urllib.parse.unquote(os.path.basename(urllib.parse.urlsplit(d["url"]).path)) or d["url"]
            # max_width_chars caps the popover: without it GTK sizes the label to the whole name and the popover runs off the window
            r.pack_start(Gtk.Label(label=name, tooltip_text=name, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, width_chars=30, max_width_chars=30), False, False, 0)
            if d["state"] == "in_progress":
                pb = Gtk.ProgressBar(fraction=d["progress"]); r.pack_start(pb, False, False, 0)
            line = Gtk.Box(spacing=6)
            lab = Gtk.Label(label=d["status"], tooltip_text=d["status"], xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=10, max_width_chars=18); lab.get_style_context().add_class("dim-label")
            line.pack_start(lab, True, True, 0)
            acts = [("Cancel", "cancel")] if d["state"] == "in_progress" else ([("Open", "open"), ("Show in Folder", "reveal")] if d["state"] == "done" else [("Retry", "retry")])
            for label, act in acts:
                b = Gtk.Button(label=label)
                b.connect("clicked", lambda _b, i=d["id"], act=act: (self.app.download_action(i, act), pop.popdown()))
                line.pack_start(b, False, False, 0)
            r.pack_start(line, False, False, 0)
            box.pack_start(r, False, False, 0)
        allb = Gtk.Button(label="Show all downloads")
        allb.connect("clicked", lambda *_: (pop.popdown(), self.open_tab("quicksilver://app/settings/settings.html#downloads")))
        box.pack_start(allb, False, False, 0)
        pop.add(box)
        pop.show_all()

    def _downloads_changed(self):
        self.b_dl.set_visible(bool(self.app.downloads))

    def _on_delete(self, *_):
        if self.lockdown is not None: return True   # hand the test in first
        if not self.private:
            self.app.save_session()
        for t in self.tabs:
            t.view.destroy()
        return False


# ───────────────────────────── the application ─────────────────────────────
class Quicksilver(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("private-window", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open a private window", None)
        self.add_main_option("tor-window", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open a private window that connects through Tor", None)
        self.add_main_option("new-window", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open a new window", None)
        self.add_main_option("app", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Open URL as its own app window, named NAME", "NAME")
        self.add_main_option("version", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Show version", None)
        self.add_main_option("test", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Run a test script inside the browser", "SCRIPT")
        self.trusted_nav, self.pending_certs, self.fav_pending = set(), {}, {}
        self.block_filter, self.upgraded, self.http_only = None, set(), set()
        self.collapsed_groups = set()
        self.downloads = []
        self._session_timer = None
        self.started = time.monotonic()

    def safe(self, fn, default=None):
        try:
            return fn()
        except Exception as e:
            print("quicksilver:", e, file=sys.stderr)
            return default

    # ---- startup
    def do_startup(self):
        Gtk.Application.do_startup(self)
        os.makedirs(DATA, exist_ok=True)
        self.store = Store(os.path.join(DATA, "quicksilver.db"))
        if not self.store.kv_get("settings"):
            self.store.kv_set("settings", {})
        self.prefs = self.store.prefs()
        self.bridge = Bridge(self)
        rp = os.path.join(UI, "lib", "Readability.js")
        self.readability_js = open(rp, encoding="utf-8").read() if os.path.exists(rp) else "class Readability{parse(){return null}}"
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.IconTheme.get_default().append_search_path(os.path.join(HERE, "branding"))
        self.apply_look()

        from extensions import ExtensionManager
        self.ext = ExtensionManager(self, DATA, HERE)
        mps = self.memory_pressure()
        if mps:
            WebKit2.WebsiteDataManager.set_memory_pressure_settings(mps)  # network process
        dm = WebKit2.WebsiteDataManager(base_data_directory=os.path.join(DATA, "web"), base_cache_directory=os.path.join(CACHE, "web"))
        self.context = self._make_context(dm)
        cm = dm.get_cookie_manager()
        cm.set_persistent_storage(os.path.join(DATA, "web", "cookies.sqlite"), WebKit2.CookiePersistentStorage.SQLITE)
        self.context.set_favicon_database_directory(os.path.join(DATA, "favicons"))
        self.web_settings = WebKit2.Settings()
        self.tor = TorProcess(self)
        self.apply_prefs()
        GLib.timeout_add_seconds(300, self.memory_saver)
        GLib.timeout_add_seconds(20, self.check_updates)
        GLib.idle_add(lambda: (self.safe(self.ext.start_all), False)[1])
        self.sync = None
        store = WebKit2.UserContentFilterStore.new(os.path.join(CACHE, "filters"))
        rules = content_blocker_json()
        store.save("quicksilver-block-v1", GLib.Bytes.new(rules.encode()), None,
                   lambda st, r, *_: setattr(self, "block_filter", self.safe(lambda: st.save_finish(r))) or self.apply_blocking(), None)

    def memory_saver(self):
        mins = self.prefs.get("memory_saver") or 0
        if mins:
            now = time.monotonic()
            for w in self.get_windows():
                if not isinstance(w, BrowserWindow):
                    continue
                for t in w.tabs:
                    idle = now - getattr(t, "last_active", now)
                    uri = t.view.get_uri() or ""
                    if (t is not w.current and not t.pinned and not t.lazy_url and uri.startswith("http")
                            and idle > mins * 60 and not t.view.is_playing_audio()):
                        t.lazy_url = uri  # reloads on next select; title and position stay
                        t.view.load_uri("about:blank")
        return True

    def cinnabar_verify(self, uri, tab):
        """Supabase's verify endpoint redirects to the project's Site URL with the session in the URL fragment;
        that Site URL isn't Quicksilver. Take the one redirect hop here and give the fragment to Cinnabar instead.
        The tokens only ever come from Supabase's own response, so a web page can't plant a session this way."""
        class Stop(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None

        def work():
            try:
                urllib.request.build_opener(Stop).open(uri, timeout=20)
            except urllib.error.HTTPError as ex:
                if ex.code in (301, 302, 303, 307, 308):
                    return urllib.parse.urlsplit(ex.headers.get("Location") or "").fragment
                raise
            return ""

        def done(frag, err):
            if err:
                frag = urllib.parse.urlencode({"error_description": f"Couldn't reach Cinnabar to check the link ({err})"})
            tab.load(CINNABAR_URL + ("#" + frag if frag else ""))
        from extensions import in_thread
        in_thread(work, done)

    def apply_blocking(self):
        for t in self.all_tabs():
            ucm = t.view.get_user_content_manager()
            if self.block_filter:  # only our own list: extensions (uBlock Origin) attach theirs to the same tabs
                ucm.remove_filter(self.block_filter)
            if self.block_filter and self.prefs["adblock"]:
                ucm.add_filter(self.block_filter)

    def upgrade(self, url):
        """http:// → https:// unless the host is local or known to lack HTTPS."""
        if not (self.prefs["https_upgrade"] and url.startswith("http://")):
            return url
        host = urllib.parse.urlsplit(url).hostname or ""
        if host in self.http_only or host == "localhost" or host.endswith((".local", ".localhost", ".test")) or re.match(r"^[\d.]+$|^\[", host):
            return url
        self.upgraded.add(host)
        return "https://" + url[7:]

    def pool_size(self):
        """How many web processes tabs are spread over (0 = one process per tab)."""
        if os.environ.get("QS_PROCS") is not None:
            return int(os.environ["QS_PROCS"])
        return {"lean": 3, "balanced": 6}.get(self.store.prefs().get("memory_mode") or "lean", 0)

    def pool_peer(self, ctx):
        """A live view in the least-loaded process group, or None to start a new process."""
        n = self.pool_size()
        if not n:
            return None
        groups = self._groups(ctx)
        if len(groups) < n:
            return None
        g = min(groups, key=len)
        return next(iter(g), None)

    def pool_add(self, ctx, view, rel=None):
        if not self.pool_size():
            return
        groups = self._groups(ctx)
        g = next((g for g in groups if rel is not None and rel in g), None)
        if g is None:
            g = weakref.WeakSet(); groups.append(g)
        g.add(view)

    def _groups(self, ctx):
        pools = self.__dict__.setdefault("_pools", {})
        groups = [g for g in pools.get(id(ctx), []) if len(g)]
        pools[id(ctx)] = groups
        return groups

    def memory_pressure(self):
        """Lean memory (default): every web process gets a small budget, so WebKit purges decoded images,
        caches and JS garbage early instead of growing. Processes are never killed for memory."""
        mode = (self.store.prefs().get("memory_mode") if hasattr(self, "store") else None) or "lean"
        limit = int(os.environ.get("QS_MEM_LIMIT") or {"lean": 110, "balanced": 300}.get(mode, 0))
        if not limit:
            return None
        m = WebKit2.MemoryPressureSettings.new()
        m.set_memory_limit(limit)
        m.set_strict_threshold(float(os.environ.get("QS_MEM_STRICT") or 0.6))
        m.set_conservative_threshold(float(os.environ.get("QS_MEM_CONS") or 0.35))
        m.set_kill_threshold(0)
        m.set_poll_interval(2.0)
        return m

    def _make_context(self, dm):
        mps = self.memory_pressure()
        props = {"website_data_manager": dm}
        if mps:
            props["memory_pressure_settings"] = mps
        if self.pool_size():  # keep pooled tabs in their process when they navigate to another site
            props["process_swap_on_cross_site_navigation_enabled"] = False
        ctx = WebKit2.WebContext(**props)
        lean = (self.store.prefs().get("memory_mode") or "lean") == "lean"
        ctx.set_cache_model(WebKit2.CacheModel.DOCUMENT_BROWSER if lean else WebKit2.CacheModel.WEB_BROWSER)
        if os.path.exists("/usr/bin/bwrap") and not os.environ.get("QS_NO_SANDBOX"):
            ctx.set_sandbox_enabled(True)
            ctx.add_path_to_sandbox(UI, True)
        ctx.set_spell_checking_enabled(True)
        ctx.set_spell_checking_languages([(os.environ.get("LANG") or "en_US").split(".")[0]])
        ctx.register_uri_scheme("quicksilver", self._serve)
        sm = ctx.get_security_manager()
        sm.register_uri_scheme_as_secure("quicksilver")
        sm.register_uri_scheme_as_cors_enabled("quicksilver")
        for scheme in ("chrome-extension", "moz-extension"):  # WebExtension pages and files
            ctx.register_uri_scheme(scheme, lambda req: self.ext.serve(req))
            sm.register_uri_scheme_as_secure(scheme)
            sm.register_uri_scheme_as_cors_enabled(scheme)
        ctx.connect("download-started", self._download_started)
        return ctx

    def tor_context(self):
        """Ephemeral storage, and every request (DNS included) through Tor's SOCKS port."""
        if not hasattr(self, "_tctx"):
            dm = WebKit2.WebsiteDataManager.new_ephemeral()
            self._tctx = self._make_context(dm)
            dm.set_itp_enabled(True)
            dm.set_network_proxy_settings(WebKit2.NetworkProxyMode.CUSTOM, WebKit2.NetworkProxySettings.new(f"socks5://127.0.0.1:{self.tor.port}", None))
        return self._tctx

    def site_settings(self, uri):
        host = urllib.parse.urlsplit(uri).hostname or ""
        if any(host == d or host.endswith("." + d) for d in CHROME_UA_SITES):
            return self.chrome_settings
        if uri.startswith(("chrome-extension://", "moz-extension://")) and getattr(self, "ext", None) and self.ext.get(host):
            return self.ext.page_settings(self.ext.get(host))
        return self.web_settings

    def tor_settings(self):
        if not hasattr(self, "_tsettings"):
            s = WebKit2.Settings()
            for name in ("user-agent", "enable-javascript", "enable-smooth-scrolling", "enable-webgl", "hardware-acceleration-policy"):
                s.set_property(name, self.web_settings.get_property(name))
            s.set_enable_webrtc(False)
            s.set_enable_media_stream(False)
            s.set_enable_developer_extras(False)
            self._tsettings = s
        return self._tsettings

    def private_context(self):
        if not hasattr(self, "_pctx"):
            self._pctx = self._make_context(WebKit2.WebsiteDataManager.new_ephemeral())
            self._pctx.get_website_data_manager().set_itp_enabled(True)
        return self._pctx

    def _serve(self, req):
        """quicksilver://app/<path> → ui/, quicksilver://cinnabar/<path> → cinnabar/web/ (no path escapes)."""
        uri = urllib.parse.urlsplit(req.get_uri())
        root = {"app": UI, "cinnabar": CINNABAR}.get(uri.netloc)
        path = os.path.normpath(os.path.join(root or UI, urllib.parse.unquote(uri.path).lstrip("/")))
        if not root or not path.startswith(root + os.sep) or not os.path.isfile(path):
            req.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "Not found", Gio.IOErrorEnum.NOT_FOUND))
            return
        data = open(path, "rb").read()
        ctype = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".png": "image/png", ".ttf": "font/ttf", ".otf": "font/otf", ".woff2": "font/woff2", ".webp": "image/webp", ".json": "application/json"}.get(os.path.splitext(path)[1], "application/octet-stream")
        req.finish(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)), len(data), ctype)

    def apply_prefs(self):
        self.prefs = self.store.prefs()
        p, s = self.prefs, self.web_settings
        s.set_enable_developer_extras(p["devtools"])
        s.set_javascript_can_open_windows_automatically(not p["popups_block"])
        s.set_enable_javascript(p["javascript"])
        s.set_enable_smooth_scrolling(p["smooth_scroll"])
        s.set_enable_webgl(True)
        s.set_enable_page_cache(p.get("memory_mode", "lean") != "lean")  # back/forward cache keeps whole old pages in RAM
        s.set_enable_webaudio(True)
        s.set_enable_media(True)
        s.set_enable_mediasource(True)
        s.set_enable_encrypted_media(True)
        s.set_enable_back_forward_navigation_gestures(True)
        s.set_media_playback_requires_user_gesture(p["autoplay"] == "block")
        s.set_default_font_size(int(p["font_size"]))
        hw = os.environ.get("QS_HW") or p["hw_accel"]
        s.set_hardware_acceleration_policy({"always": WebKit2.HardwareAccelerationPolicy.ALWAYS, "never": WebKit2.HardwareAccelerationPolicy.NEVER}.get(hw, WebKit2.HardwareAccelerationPolicy.ALWAYS))
        s.set_user_agent_with_application_details("Quicksilver", VERSION)
        c = self.__dict__.setdefault("chrome_settings", WebKit2.Settings())
        for spec in s.list_properties():
            if spec.flags & 3 == 3 and not spec.flags & 8:  # readable, writable, not construct-only
                c.set_property(spec.name, s.get_property(spec.name))
        c.set_user_agent(CHROME_UA)
        dm = self.context.get_website_data_manager()
        dm.set_itp_enabled(p["itp"])
        dm.get_cookie_manager().set_accept_policy({"all": WebKit2.CookieAcceptPolicy.ALWAYS, "none": WebKit2.CookieAcceptPolicy.NEVER}.get(p["cookies"], WebKit2.CookieAcceptPolicy.NO_THIRD_PARTY))
        self.context.set_spell_checking_enabled(p["spellcheck"])

    def set_pref_quiet(self, key, value):
        p = self.store.kv_get("prefs", {}) or {}
        p[key] = value
        self.store.kv_set("prefs", p)
        self.prefs[key] = value

    def apply_look(self):
        mode, accent, apply_chrome = self.store.look()
        if mode == "system":
            try:
                dark = Gio.Settings.new("org.gnome.desktop.interface").get_string("color-scheme") == "prefer-dark"
            except Exception:
                dark = True
        else:
            dark = mode != "light"
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", dark)
        ICON_COLOR["c"] = THEME_COLORS["dark" if dark else "light"]["muted"]
        for img in list(_icon_images):
            name, size, color = img._qs_icon
            if color is None:
                img.set_from_surface(_icon_surface(name, size, ICON_COLOR["c"]))
        css = ""
        if apply_chrome:
            colors = {**THEME_COLORS["dark" if dark else "light"], "accent": accent}
            css = "".join(f"@define-color qs_{k} {v};\n" for k, v in colors.items())
            css += open(os.path.join(HERE, "style.css"), encoding="utf-8").read()
        self.css.load_from_data(css.encode())

    # ---- command line / windows
    def do_handle_local_options(self, options):
        if options.contains("version"):  # answer here, without handing off to a running instance
            print(f"Quicksilver {VERSION} {CHANNEL} — WebKitGTK {WebKit2.get_major_version()}.{WebKit2.get_minor_version()}.{WebKit2.get_micro_version()}")
            return 0
        return -1

    def do_command_line(self, cmd):
        opts = cmd.get_options_dict().end().unpack()
        args = [a for a in cmd.get_arguments()[1:] if not a.startswith("-")]
        if opts.get("test") and cmd.get_is_remote():
            # never run scripts handed over by another process (e.g. a sandboxed copy) inside this one
            cmd.printerr_literal("--test only runs in a fresh instance (close Quicksilver or use --profile NAME)\n")
            return 1
        if opts.get("version"):
            cmd.print_literal(f"Quicksilver {VERSION} {CHANNEL} — WebKitGTK {WebKit2.get_major_version()}.{WebKit2.get_minor_version()}.{WebKit2.get_micro_version()}\n")
            return 0
        urls = [to_url(a) or (GLib.filename_to_uri(os.path.abspath(a), None) if os.path.exists(a) else self.search_url(a)) for a in args]
        wins = [w for w in self.get_windows() if isinstance(w, BrowserWindow) and not w.private]
        if opts.get("app") and urls:
            same = [w for w in self.get_windows() if getattr(w, "app_name", None) == opts["app"]]
            if same: same[0].present()
            else: self.new_window(url=urls[0]).app_mode(opts["app"])
        elif opts.get("tor-window"):
            self.new_window(tor=True, url=urls[0] if urls else None)
        elif opts.get("private-window"):
            self.new_window(private=True, url=urls[0] if urls else None)
        elif not wins:
            restored = not opts.get("new-window") and self.prefs["startup"] == "restore" and self.restore_session()
            first_run = not self.store.kv_get("setup_done") and not opts.get("test") and not opts.get("new-window")
            w = restored or self.new_window(url=None if urls else (WELCOME_URL if first_run else (self.prefs["homepage"] or HOME_URL)))
            for u in urls:
                w.open_tab(u)
            if first_run and restored:
                w.open_tab(WELCOME_URL)
        elif opts.get("new-window"):
            self.new_window(url=urls[0] if urls else HOME_URL)
        else:
            w = wins[0]
            for u in urls or [HOME_URL]:
                w.open_tab(u)
            w.present()
        if opts.get("test"):
            run_test_script(self, opts["test"])
        return 0

    def new_window(self, private=False, url=HOME_URL, tor=False):
        if tor:
            self.tor.start()
        w = BrowserWindow(self, private=private, tor=tor)
        if tor:
            w.show_tor_status()
        if url is not False and (url or not w.tabs):
            w.open_tab(url or HOME_URL)
        w.present()
        return w

    def all_tabs(self):
        return [t for w in self.get_windows() if isinstance(w, BrowserWindow) for t in w.tabs]

    def tab_by_id(self, tid):
        return next((t for t in self.all_tabs() if id(t) == tid), None) if tid else None

    def move_to_new_window(self, tab):
        w = self.new_window(private=tab.win.private, url=False)
        w.open_tab(tab.uri)
        tab.win.close_tab(tab)

    def open_app_link(self, uri, tab, typed=False):
        """A link for another app: open it with the app this computer has for it. A page has to ask first, like other browsers."""
        sch = app_scheme(uri); app = Gio.AppInfo.get_default_for_uri_scheme(sch)
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(tab.view.get_uri() or ""))
        allowed = self.__dict__.setdefault("app_link_ok", set())
        def go(remember=False):
            if remember: allowed.add((origin, sch))
            try: Gio.AppInfo.launch_default_for_uri(uri, None)
            except GLib.Error as e: tab.win.ask(tab, f"{app.get_display_name() if app else 'The app'} couldn't open that link: {e.message}", [("OK", lambda _r: None)])
        if app is None:
            name, appid = APP_HELP.get(sch, (None, None))
            if appid:
                tab.win.ask(tab, f"This is a {name} link, and {name} isn't installed. Install it, then open the link again.",
                            [(f"Install {name}", lambda _r: subprocess_run(["mercury", "-c", f"install {appid}"])), ("Not now", lambda _r: None)])
            else:
                tab.win.ask(tab, f"No app on this computer opens {sch}: links.", [("OK", lambda _r: None)])
            return
        if typed or (origin, sch) in allowed: go(); return
        who = urllib.parse.urlsplit(origin).netloc or "This page"
        tab.win.ask(tab, f"{who} wants to open {app.get_display_name()}.", [(f"Open {app.get_display_name()}", go), ("Cancel", lambda _r: None)], remember=True)

    def search_url(self, query, engine=None):
        tpl = ENGINES.get(engine or self.prefs["engine"], ENGINES["Google"])[0]
        return tpl.format(q=urllib.parse.quote_plus(query))

    def emit(self, kind, args):
        """Push an event to every open Quicksilver page (storage / bookmark changes)."""
        if getattr(self, "sync", None) and (kind in ("bookmarks", "extensions") or kind == "storage" and args and isinstance(args[0], dict) and "settings" in args[0]):
            self.sync.soon(5)
        js = f"window.qsEmit && qsEmit({json.dumps(kind)}, {json.dumps(args)})"
        for t in self.all_tabs():
            if (t.view.get_uri() or "").startswith("quicksilver://app/"):
                t.view.evaluate_javascript(js, -1, None, None, None, None, None)

    def bookmarks_changed(self):
        for w in self.get_windows():
            if isinstance(w, BrowserWindow) and w.current:
                w.tab_updated(w.current)

    # ---- session
    def save_session_soon(self):
        if self._session_timer is None:
            self._session_timer = GLib.timeout_add_seconds(3, lambda: (self.save_session(), False)[1])

    def save_session(self):
        self._session_timer = None
        if getattr(self, "sync", None):
            self.sync.soon(15)  # open tabs changed
        wins = []
        for w in self.get_windows():
            if isinstance(w, BrowserWindow) and not w.private and w.tabs:
                wins.append({"tabs": [{"url": t.uri, "title": t.title.get_text(), "pinned": t.pinned, "group": t.group} for t in w.tabs if t.uri and t.uri != "about:blank"],
                             "current": w.tabs.index(w.current) if w.current in w.tabs else 0})
        tmp = os.path.join(DATA, "session.json.tmp")
        with open(tmp, "w") as f:
            json.dump({"windows": wins, "saved": time.time()}, f)
        os.replace(tmp, os.path.join(DATA, "session.json"))

    def restore_session(self):
        try:
            data = json.load(open(os.path.join(DATA, "session.json")))
        except Exception:
            return False
        made = False
        for wd in data.get("windows", []):
            if not wd.get("tabs"):
                continue
            w = BrowserWindow(self)
            for td in wd["tabs"]:
                t = w.add_tab(Tab(w, url=td["url"], lazy_title=td.get("title", "")), select=False)
                t.group = td.get("group", "")
                if td.get("pinned"):
                    t.set_pinned(True)
            w.refresh_groups()
            w.select_tab(w.tabs[min(wd.get("current", 0), len(w.tabs) - 1)])
            w.present()
            made = w
        return made

    # ---- updates (updater.py): checked once a day, and from the menu
    def check_updates(self, manual=False):
        import updater
        if not manual and time.time() - (self.store.kv_get("update_checked") or 0) < 86400:
            return False
        self.store.kv_set("update_checked", time.time())

        def work():
            try:
                v, assets = updater.latest(); err = None
            except Exception as e:
                v, assets, err = None, {}, e
            GLib.idle_add(lambda: self._update_found(v, assets, err, manual) and False)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _update_found(self, v, assets, err, manual):
        import updater
        w = self.get_active_window()
        if not isinstance(w, BrowserWindow) or not w.current:
            return
        if err:
            if manual:
                w.ask(w.current, f"Couldn't check for updates ({err}).", [])
            return
        if updater.vtuple(v) <= updater.vtuple(VERSION):
            if manual:
                w.ask(w.current, f"Quicksilver {VERSION} is the newest version.", [])
            return
        kind = updater.install_kind()
        if kind == "mercury":
            w.ask(w.current, f"Quicksilver {v} is out (you have {VERSION}). It comes with Mercury's updates.", [("Open Updates", lambda _: subprocess.Popen(["trident-settings", "--page", "updates"], start_new_session=True))])
        elif updater.pick(v, assets, kind):
            w.ask(w.current, f"Quicksilver {v} is out (you have {VERSION}).", [("Update now", lambda _: self._install_update(w, v, assets, kind)), ("Later", lambda _: None)])
        else:
            w.ask(w.current, f"Quicksilver {v} is out (you have {VERSION}).", [("Download", lambda _: w.open_tab(updater.page(v)))])

    def _install_update(self, w, v, assets, kind):
        import updater

        def work():
            try:
                r = updater.install(v, assets, kind); ok, why = r.returncode == 0, (r.stderr or r.stdout).strip()[-300:]
            except Exception as e:
                ok, why = False, str(e)
            GLib.idle_add(lambda: done(ok, why) and False)

        def done(ok, why):
            if not w.current:
                return
            if ok:
                w.ask(w.current, f"Quicksilver {v} is installed. Restart to use it.", [("Restart now", lambda _: self.restart())])
            elif "dismissed" in why.lower() or "not authorized" in why.lower():
                w.ask(w.current, "The update wasn't installed: the password prompt was closed.", [])
            else:
                w.ask(w.current, f"The update wasn't installed. {why}", [])
        w.ask(w.current, f"Downloading Quicksilver {v}…", [])
        threading.Thread(target=work, daemon=True).start()

    def restart(self):
        exe = shutil.which("quicksilver") or os.path.join(HERE, "quicksilver.py")
        subprocess.Popen(["sh", "-c", 'sleep 2; exec "$0"', exe], start_new_session=True)
        self.quit_all()

    def quit_all(self):
        self.save_session()
        if self.prefs["clear_on_exit"]:
            self.context.get_website_data_manager().clear(WebKit2.WebsiteDataTypes.ALL, 0, None, None, None)
        self.tor.stop()
        self.quit()

    # ---- downloads
    def _download_started(self, ctx, dl):
        rec = {"id": len(self.downloads) + 1, "dl": dl, "url": dl.get_request().get_uri(), "path": "", "state": "in_progress", "error": "",
               "private": ctx is not self.context, "started": time.time()}
        self.downloads.insert(0, rec)

        def dest(d, suggested):
            folder = self.prefs["download_dir"] or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~/Downloads")
            os.makedirs(folder, exist_ok=True)
            name = os.path.basename(suggested or "download") or "download"
            if self.prefs["ask_download"]:
                fc = Gtk.FileChooserNative.new("Save File", self.get_active_window(), Gtk.FileChooserAction.SAVE, "Save", "Cancel")
                fc.set_current_folder(folder); fc.set_current_name(name); fc.set_do_overwrite_confirmation(True)
                if fc.run() != Gtk.ResponseType.ACCEPT:
                    d.cancel(); return True
                path = fc.get_filename()
            else:
                base, ext = os.path.splitext(name)
                path, n = os.path.join(folder, name), 1
                while os.path.exists(path):
                    path = os.path.join(folder, f"{base} ({n}){ext}"); n += 1
            rec["path"] = path
            d.set_destination(path)
            return True

        def finished(d):
            if rec["state"] == "in_progress":
                rec["state"] = "done"
            self._persist_download(rec)
            self._downloads_ui()

        def failed(d, err):
            rec["state"] = "cancelled" if err.matches(WebKit2.download_error_quark(), WebKit2.DownloadError.CANCELLED_BY_USER) else "failed"
            rec["error"] = err.message
        dl.connect("decide-destination", dest)
        dl.connect("finished", finished)
        dl.connect("failed", failed)
        dl.connect("notify::estimated-progress", lambda *_: self._downloads_ui(throttle=True))
        self._downloads_ui()

    def _persist_download(self, rec):
        if not rec["private"]:
            size = os.path.getsize(rec["path"]) if rec["path"] and os.path.exists(rec["path"]) else 0
            self.store.db.execute("INSERT INTO downloads(url,path,state,size,started) VALUES(?,?,?,?,?)", (rec["url"], rec["path"], rec["state"], size, rec["started"]))
            self.store.db.commit()

    def _downloads_ui(self, throttle=False):
        now = time.monotonic()
        if throttle and now - getattr(self, "_dl_tick", 0) < 0.5:
            return
        self._dl_tick = now
        self._downloads_notch()
        for w in self.get_windows():
            if isinstance(w, BrowserWindow):
                w._downloads_changed()

    def _downloads_notch(self):
        """On Mercury, downloads in progress show in the notch (see trident/notch.py). Private windows never do."""
        d = os.path.expanduser("~/.cache/mercury/notch")
        if not os.path.isdir(os.path.dirname(d)):
            return
        os.makedirs(d, exist_ok=True)
        for r in self.downloads:
            p = os.path.join(d, f"quicksilver-dl-{r['id']}.json")
            if r["state"] != "in_progress" or r["private"]:
                if os.path.exists(p):
                    os.remove(p)
                continue
            act = {"title": "Downloading", "sub": os.path.basename(r["path"] or r["url"])[:80], "progress": r["dl"].get_estimated_progress(),
                   "icon": "folder-download-symbolic", "until": time.time() + 30, "started": r["started"], "open": "quicksilver quicksilver://app/settings/settings.html#downloads"}
            with open(p + ".tmp", "w") as f:
                json.dump(act, f)
            os.replace(p + ".tmp", p)

    def downloads_list(self):
        out = []
        for r in self.downloads:
            dl = r["dl"]
            rec_len, total = dl.get_received_data_length(), (dl.get_response().get_content_length() if dl.get_response() else 0)
            status = {"in_progress": f"{_size(rec_len)}{' of ' + _size(total) if total else ''}", "done": _size(rec_len) + " — done",
                      "cancelled": "Cancelled", "failed": "Failed: " + r["error"]}[r["state"]]
            out.append({"id": r["id"], "url": r["url"], "path": r["path"], "state": r["state"], "progress": dl.get_estimated_progress(),
                        "status": status, "started": r["started"], "exists": bool(r["path"] and os.path.exists(r["path"]))})
        live = {r["path"] for r in self.downloads}
        for row in self.store.db.execute("SELECT * FROM downloads ORDER BY started DESC LIMIT 200"):
            if row["path"] not in live:
                out.append({"id": -row["id"], "url": row["url"], "path": row["path"], "state": row["state"], "progress": 1, "started": row["started"],
                            "status": _size(row["size"]) + (" — done" if row["state"] == "done" else " — " + row["state"]), "exists": os.path.exists(row["path"] or "")})
        return out

    def download_action(self, did, action):
        rec = next((r for r in self.downloads if r["id"] == did), None)
        path = rec["path"] if rec else (self.store.db.execute("SELECT path FROM downloads WHERE id=?", (-did,)).fetchone() or [""])[0]
        url = rec["url"] if rec else (self.store.db.execute("SELECT url FROM downloads WHERE id=?", (-did,)).fetchone() or [""])[0]
        if action == "cancel" and rec:
            rec["dl"].cancel()
        elif action == "open" and path:
            subprocess_open(path)
        elif action == "reveal" and path:
            try:
                Gio.DBusProxy.new_for_bus_sync(Gio.BusType.SESSION, 0, None, "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                                               "org.freedesktop.FileManager1", None).call_sync("ShowItems", GLib.Variant("(ass)", ([GLib.filename_to_uri(path)], "")), 0, -1, None)
            except Exception:
                subprocess_open(os.path.dirname(path))
        elif action == "retry" and url:
            self.context.download_uri(url)
        elif action == "remove":
            if rec:
                self.downloads.remove(rec)
            else:
                self.store.db.execute("DELETE FROM downloads WHERE id=?", (-did,)); self.store.db.commit()
        elif action == "clear":
            self.downloads = [r for r in self.downloads if r["state"] == "in_progress"]
            self.store.db.execute("DELETE FROM downloads"); self.store.db.commit()
        self._downloads_ui()

    # ---- site data
    TYPES = {"cookies": WebKit2.WebsiteDataTypes.COOKIES, "cache": WebKit2.WebsiteDataTypes.MEMORY_CACHE | WebKit2.WebsiteDataTypes.DISK_CACHE,
             "localStorage": WebKit2.WebsiteDataTypes.LOCAL_STORAGE | WebKit2.WebsiteDataTypes.SESSION_STORAGE,
             "indexedDB": WebKit2.WebsiteDataTypes.INDEXEDDB_DATABASES, "serviceWorkers": WebKit2.WebsiteDataTypes.SERVICE_WORKER_REGISTRATIONS,
             "other": WebKit2.WebsiteDataTypes.OFFLINE_APPLICATION_CACHE | WebKit2.WebsiteDataTypes.HSTS_CACHE | WebKit2.WebsiteDataTypes.DOM_CACHE | WebKit2.WebsiteDataTypes.ITP}

    def clear_data(self, types, range_s, done):
        """Clear the chosen data types for the last `range_s` seconds (0 = all time)."""
        mask = 0
        for t in types:
            mask |= self.TYPES.get(t, 0)
        if "history" in types:
            self.store.delete_history(start=time.time() - range_s if range_s else 0)
        if "downloads" in types:
            self.download_action(0, "clear")
        if "permissions" in types:
            self.store.db.execute("DELETE FROM permissions"); self.store.db.commit()
        if not mask:
            return done()
        self.context.get_website_data_manager().clear(WebKit2.WebsiteDataTypes(mask), int(range_s * 1_000_000), None,
                                                      lambda m, r, *_: (m.clear_finish(r), done()), None)

    def list_site_data(self, ok):
        def got(m, r, *_):
            items = m.fetch_finish(r)
            ok(sorted(({"domain": i.get_name(), "cookies": bool(i.get_types() & WebKit2.WebsiteDataTypes.COOKIES),
                        "size": i.get_size(WebKit2.WebsiteDataTypes.ALL)} for i in items), key=lambda x: x["domain"]))
        self.context.get_website_data_manager().fetch(WebKit2.WebsiteDataTypes.ALL, None, got, None)

    def remove_site_data(self, domain, done):
        mgr = self.context.get_website_data_manager()

        def got(m, r, *_):
            items = [i for i in m.fetch_finish(r) if i.get_name() == domain or domain.endswith("." + i.get_name())]
            if not items:
                return done()
            m.remove(WebKit2.WebsiteDataTypes.ALL, items, None, lambda m2, r2, *_: (m2.remove_finish(r2), done()), None)
        mgr.fetch(WebKit2.WebsiteDataTypes.ALL, None, got, None)

    def store_import(self, data):
        existing = {r[0] for r in self.store.db.execute("SELECT url FROM bookmarks WHERE kind='bookmark'")}
        folder = self.store.bm_create("home", "Imported")["id"] if data["bookmarks"] else None
        n = 0
        for title, url in data["bookmarks"]:
            if url not in existing:
                self.store.bm_create(folder, title or url, url); existing.add(url); n += 1
        self.store.db.executemany("INSERT INTO history(url,title,visit_time) VALUES(?,?,?)", data["history"])
        self.store.db.commit()
        return {"bookmarks": n, "history": len(data["history"])}

    def engine_info(self):
        return {"product": "Quicksilver", "version": VERSION + " " + CHANNEL, "channel": CHANNEL, "engine": "WebKit",
                "webkit": f"{WebKit2.get_major_version()}.{WebKit2.get_minor_version()}.{WebKit2.get_micro_version()}",
                "gtk": f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}",
                "userAgent": self.web_settings.get_user_agent(), "sandbox": self.context.get_sandbox_enabled(),
                "itp": self.context.get_website_data_manager().get_itp_enabled(), "processModel": "one web process per tab (multi-process)",
                "dataDir": DATA, "python": sys.version.split()[0], "startupMs": round((getattr(self, "first_paint", time.monotonic()) - self.started) * 1000)}

    def pick_folder(self, win):
        d = Gtk.FileChooserNative.new("Choose download folder", win, Gtk.FileChooserAction.SELECT_FOLDER, "Select", "Cancel")
        return d.get_filename() if d.run() == Gtk.ResponseType.ACCEPT else None


def _size(n):
    n = n or 0
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


# ───────────────────────────── in-process test driver ─────────────────────────────
def run_test_script(app, path):
    """Run a test script inside the browser. The script defines `run(qs)`, a
    generator that yields commands: ("sleep", s), ("eval", tab, js),
    ("load", tab, url[, timeout]), ("shot", path). Results are sent back."""
    import cairo
    ns = {"__file__": os.path.abspath(path), "app": app, "Gtk": Gtk, "WebKit2": WebKit2, "GLib": GLib, "HOME_URL": HOME_URL, "to_url": to_url, "pw_list": pw_list}
    exec(compile(open(path).read(), path, "exec"), ns)
    gen = ns["run"](app)

    def step(value=None):
        try:
            cmd = gen.send(value)
        except StopIteration:
            return
        except Exception:
            import traceback; traceback.print_exc()
            app.quit(); return
        kind = cmd[0]
        if kind == "sleep":
            GLib.timeout_add(int(cmd[1] * 1000), lambda: (step(), False)[1])
        elif kind == "eval":
            def done(o, r, *_):
                try:
                    v = o.call_async_javascript_function_finish(r)
                    res = json.loads(v.to_json(0) or "null")
                except Exception as e:
                    res = {"error": str(e)}
                step(res)
            cmd[1].view.call_async_javascript_function(cmd[2], -1, None, None, None, None, done, None)
        elif kind == "load":
            tab, url = cmd[1], cmd[2]
            t0, state = time.monotonic(), {"done": False}

            def fin(v, ev):
                if ev == WebKit2.LoadEvent.FINISHED and not state["done"]:
                    state["done"] = True
                    GLib.timeout_add(1500, lambda: (step(round((time.monotonic() - t0) * 1000)), False)[1])
            hid = tab.view.connect("load-changed", fin)

            def timeout():
                if not state["done"]:
                    state["done"] = True
                    tab.view.disconnect(hid)
                    step(-1)
                return False
            GLib.timeout_add(int(cmd[3] * 1000 if len(cmd) > 3 else 30000), timeout)
            tab.load(url)
        elif kind == "shot":
            win = cmd[1] if len(cmd) > 2 else app.get_active_window()
            out = cmd[-1]
            body = win.get_child()
            tb = win.get_titlebar()
            th = tb.get_allocated_height() if tb is not None and tb.get_visible() else 0
            ba = body.get_allocation()
            W, H = max(ba.width, tb.get_allocated_width() if th else 0), th + ba.height
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
            cr = cairo.Context(surf)
            Gtk.render_background(win.get_style_context(), cr, 0, 0, W, H)
            if th:
                cr.save(); tb.draw(cr); cr.restore()
            cr.translate(0, th)
            body.draw(cr)
            view = win.current.view

            def snap(v, r, *_):
                try:
                    page = v.get_snapshot_finish(r)
                    x, y = view.translate_coordinates(body, 0, 0)
                    cr.set_source_surface(page, x, y); cr.paint()
                except Exception as e:
                    print("snapshot failed:", e)
                surf.write_to_png(out)
                step(out)
            view.get_snapshot(WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE, None, snap, None)
    GLib.timeout_add(1500, lambda: (step(), False)[1])


if __name__ == "__main__":
    argv = sys.argv[:]
    if "--profile" in argv:  # separate profile: own data dir, own app instance
        i = argv.index("--profile")
        name = re.sub(r"[^\w-]", "", argv[i + 1]) if i + 1 < len(argv) else ""
        del argv[i:i + 2]
        if name and name != "default":
            DATA = os.path.join(os.path.dirname(DATA), "profiles", name)
            CACHE = os.path.join(CACHE, "profiles", name)
            APP_ID += "." + name.replace("-", "_")
    sys.exit(Quicksilver().run(argv))
