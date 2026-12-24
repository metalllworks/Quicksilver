"""Quicksilver extensions: runs Chrome (MV2/MV3), Edge and Firefox WebExtensions on WebKitGTK.

WebKitGTK has no extension engine, so this module provides one:
  * installs from the Chrome Web Store, Edge Add-ons, Firefox Add-ons (AMO), or a .crx/.xpi/.zip file
  * serves extension files at chrome-extension://<id>/ (moz-extension:// too)
  * injects content scripts/CSS into each extension's own isolated JS world
  * runs background pages / MV3 service workers in hidden web views
  * implements the chrome.* / browser.* API (ext/api.js) with this file as the native side
  * hosts devtools_page panels in a window of their own, tied to a tab
  * compiles declarativeNetRequest block/allow/upgradeScheme rules to WebKit's content blocker
Not supported yet: blocking webRequest, DNR redirect/modifyHeaders, native messaging.
"""
import base64, hashlib, io, json, os, re, secrets, shutil, struct, time, urllib.parse, urllib.request, zipfile
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, JavaScriptCore, Soup, WebKit2

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
STORES = [
    ("chrome", re.compile(r"^https://(?:chromewebstore\.google\.com/detail/(?:[^/?#]+/)?|chrome\.google\.com/webstore/detail/(?:[^/?#]+/)?)([a-p]{32})")),
    ("edge", re.compile(r"^https://microsoftedge\.microsoft\.com/addons/detail/(?:[^/?#]+/)?([a-p]{32})")),
    ("firefox", re.compile(r"^https://addons\.mozilla\.org/(?:[^/]+/)?(?:firefox|android)/addon/([^/?#]+)")),
]
STORE_PAGES = ["https://chromewebstore.google.com/*", "https://chrome.google.com/*", "https://microsoftedge.microsoft.com/*", "https://addons.mozilla.org/*"]
MAX_PACKAGE = 150 * 1024 * 1024
PERMISSION_TEXT = {
    "<all_urls>": "Read and change all your data on all websites", "tabs": "Read your browsing history",
    "history": "Read and change your browsing history", "bookmarks": "Read and change your bookmarks",
    "cookies": "Read and change cookies", "downloads": "Manage your downloads", "notifications": "Display notifications",
    "clipboardRead": "Read data you copy and paste", "clipboardWrite": "Modify data you copy and paste",
    "geolocation": "Detect your physical location", "management": "Manage your apps, extensions, and themes",
    "nativeMessaging": "Communicate with cooperating native applications", "privacy": "Change your privacy-related settings",
    "proxy": "Change your proxy settings", "webNavigation": "Read your browsing history", "topSites": "Read a list of your most frequently visited websites",
}
UNSUPPORTED = {"webRequestBlocking": "blocking web requests", "nativeMessaging": "native messaging",
               "proxy": "proxy control", "debugger": "the debugger API"}


def in_thread(work, done):
    """Run work() in a thread, then done(result, error) on the GTK main loop."""
    import threading

    def run():
        try:
            r, err = work(), None
        except Exception as ex:
            r, err = None, ex
        GLib.idle_add(lambda: (done(r, err), False)[1])
    threading.Thread(target=run, daemon=True).start()


def notify(app, title, body=""):
    n = Gio.Notification.new(title)
    if body:
        n.set_body(body)
    app.send_notification(None, n)


def _letters(hexstr):
    return "".join("abcdefghijklmnop"[int(c, 16)] for c in hexstr[:32])


def chrome_id_from_key(key_b64):
    return _letters(hashlib.sha256(base64.b64decode(key_b64)).hexdigest())


def crx_to_zip(data):
    if data[:4] == b"Cr24":
        ver = struct.unpack("<I", data[4:8])[0]
        if ver == 3:
            return data[12 + struct.unpack("<I", data[8:12])[0]:]
        if ver == 2:
            pk, sig = struct.unpack("<II", data[8:16])
            return data[16 + pk + sig:]
        raise ValueError("Unsupported CRX version %d" % ver)
    if data[:2] != b"PK":
        raise ValueError("Not an extension package")
    return data


def match_to_webkit(p):
    """Chrome match pattern -> WebKit allow-list patterns."""
    if p in ("<all_urls>", "*://*/*"):
        return ["http://*/*", "https://*/*"]
    m = re.match(r"^(\*|https?|file|wss?|ftp)://([^/]*)(/.*)$", p)
    if not m:
        return []
    scheme, host, path = m.groups()
    schemes = ["http", "https"] if scheme == "*" else [scheme]
    return [f"{s}://{host}{path}" for s in schemes]


def match_url(pattern, url):
    if pattern == "<all_urls>":
        return url.startswith(("http:", "https:", "file:"))
    m = re.match(r"^(\*|[a-z-]+)://([^/]*)(/.*)$", pattern)
    if not m:
        return False
    scheme, host, path = m.groups()
    u = urllib.parse.urlsplit(url)
    if scheme == "*" and u.scheme not in ("http", "https") or scheme != "*" and scheme != u.scheme:
        return False
    h = u.hostname or ""
    if host != "*" and not (host.startswith("*.") and (h == host[2:] or h.endswith(host[1:])) or h == host):
        return False
    rx = "^" + re.escape(path).replace(r"\*", ".*") + "$"
    return re.match(rx, (u.path or "/") + ("?" + u.query if u.query else "")) is not None


# ---- ad-block filter lists (uBlock Origin & co.) -> WebKit content-blocker rules ---------------------
# WebKit has no blocking webRequest, so extensions that ship ABP/uBO-syntax lists (uBO's assets/) get those
# lists compiled to WebKit's native content blocker instead: network blocks + element hiding, run by WebKit itself.
# Not supported: regex filters, scriptlets (+js), redirects, removeparam and procedural cosmetics (:has-text, …) are skipped; a full uBO engine would need WebKit request hooks.
_TYPES = {"script": "script", "image": "image", "stylesheet": "style-sheet", "css": "style-sheet", "font": "font", "media": "media",
          "xmlhttprequest": "fetch", "xhr": "fetch", "subdocument": "document", "frame": "document", "ping": "ping", "beacon": "ping",
          "websocket": "websocket", "popup": "popup", "other": "other", "object": "other"}
_IGNORED_OPTS = {"match-case", "important", "all", "strict1p", "strict3p", "1p", "first-party", "3p", "third-party", "~third-party", "~3p", "~1p"}
_SAFE_PSEUDO = {"not", "nth-child", "nth-of-type", "nth-last-child", "first-child", "last-child", "first-of-type", "last-of-type",
                "only-child", "has", "is", "where", "empty", "root", "link"}


def _abp_regex(pat):
    rx, i = "", 0
    if pat.startswith("||"):
        rx, pat = "^[a-z][a-z0-9.+-]*:(//)?([^/]+\\.)?", pat[2:]
    elif pat.startswith("|"):
        rx, pat = "^", pat[1:]
    end = pat.endswith("|")
    pat = pat.rstrip("|")
    for ch in pat:
        rx += ".*" if ch == "*" else "[^a-z0-9_.%-]" if ch == "^" else re.escape(ch) if not ch.isalnum() else ch
    return (rx + ("$" if end else "")) or ".*"


def _domains(spec, sep):
    """(only on, never on, whether an entry WebKit can't express was left out). Entities like google.* can't be."""
    pos, neg, lost = [], [], False
    for d in spec.split(sep):
        d = d.strip().lower()
        if not d:
            continue
        if "*" in d or "/" in d or not d.isascii():
            lost = True; continue
        (neg if d.startswith("~") else pos).append("*" + d.lstrip("~"))
    return pos, neg, lost


# Content blockers must never touch extension pages or Quicksilver's own pages, as in Chrome.
_OWN_PAGES = [{"trigger": {"url-filter": rx}, "action": {"type": "ignore-previous-rules"}} for rx in ("^chrome-extension:", "^moz-extension:", "^quicksilver:")] + \
    [{"trigger": {"url-filter": ".*", "if-top-url": ["^chrome-extension:", "^moz-extension:", "^quicksilver:"]}, "action": {"type": "ignore-previous-rules"}}]


# ---- declarativeNetRequest -> WebKit content-blocker rules -------------------------------------------
# WebKit's content blocker can block, allow (ignore-previous-rules) and upgrade to https, so those DNR actions run
# natively. redirect and modifyHeaders need request hooks WebKitGTK doesn't have; those rules are skipped and counted.
_DNR_TYPES = {"stylesheet": "style-sheet", "script": "script", "image": "image", "font": "font", "object": "other",
              "xmlhttprequest": "fetch", "ping": "ping", "csp_report": "other", "media": "media", "websocket": "websocket",
              "webtransport": "other", "webbundle": "other", "other": "other"}
_DNR_ALL = ["main_frame", "sub_frame"] + list(_DNR_TYPES)
_DNR_ACTIONS = {"upgradeScheme": (0, "make-https"), "block": (1, "block"), "allow": (2, "ignore-previous-rules"), "allowAllRequests": (2, "ignore-previous-rules")}
_HOST_RX = "^[a-z][a-z0-9.+-]*:(//)?([^/]+\\.)?"


def dnr_regex_ok(rx):
    """Whether WebKit's content-blocker regex subset can run this regexFilter."""
    if not rx or not rx.isascii() or re.search(r"\\[dDwWsSbB1-9]|\(\?|[{}|]", rx):
        return False
    try:
        re.compile(rx); return True
    except re.error:
        return False


_DNR_CONDITIONS = {"urlFilter", "regexFilter", "isUrlFilterCaseSensitive", "resourceTypes", "excludedResourceTypes", "initiatorDomains", "excludedInitiatorDomains",
                   "domains", "excludedDomains", "requestDomains", "domainType", "requestMethods"}


def dnr_to_webkit(rules):
    """DNR rules -> ([(priority, order, WebKit rule)] sorted the way WebKit applies them, number skipped).
    A block rule with a condition WebKit can't express is skipped, never widened; an allow rule loses the condition."""
    out, skipped = [], 0
    for r in rules:
        try:
            act, cond = r.get("action") or {}, r.get("condition") or {}
            kind = _DNR_ACTIONS.get(act.get("type"))
            if not kind or cond.get("tabIds") or cond.get("excludedTabIds"):
                skipped += 1; continue
            allow, uf, req = kind[0] == 2, cond.get("urlFilter") or "", cond.get("requestDomains") or []
            ini = cond.get("initiatorDomains") or cond.get("domains") or []
            exc = cond.get("excludedInitiatorDomains") or cond.get("excludedDomains") or []
            if not allow and (any(cond[k] for k in cond if k not in _DNR_CONDITIONS) or cond.get("requestMethods") or (ini and exc)
                              or (req and (uf.startswith("|") or cond.get("regexFilter")))):
                skipped += 1; continue
            if cond.get("regexFilter"):
                if not dnr_regex_ok(cond["regexFilter"]):
                    skipped += 1; continue
                urls = [cond["regexFilter"]]
            elif req and not uf.startswith("|"):
                tail = "(/.*)?" + _abp_regex(uf) if uf else "[:/]"
                urls = [_HOST_RX + re.escape(d.lower()) + ("(:[0-9]+)?" if uf else "") + tail for d in req if d.isascii()]
            else:
                urls = [_abp_regex(uf or "*")]
            types = cond.get("resourceTypes") or [t for t in _DNR_ALL if t != "main_frame" and t not in (cond.get("excludedResourceTypes") or [])]
            if act["type"] == "allowAllRequests":
                types = [t for t in types if t in ("main_frame", "sub_frame")] or ["main_frame"]
            trig = {}
            if cond.get("isUrlFilterCaseSensitive"):
                trig["url-filter-is-case-sensitive"] = True
            if cond.get("domainType") in ("firstParty", "thirdParty"):
                trig["load-type"] = ["first-party" if cond["domainType"] == "firstParty" else "third-party"]
            if ini:
                trig["if-domain"] = ["*" + d.lower() for d in ini if d.isascii()]
                if not trig["if-domain"]:
                    skipped += 1; continue
            elif exc:
                trig["unless-domain"] = ["*" + d.lower() for d in exc if d.isascii()]
            frames = [t for t in types if t in ("main_frame", "sub_frame")]
            other = sorted({_DNR_TYPES[t] for t in types if t in _DNR_TYPES})
            groups = [{"resource-type": other}] if other else []
            if len(frames) == 2:
                groups.append({"resource-type": ["document"]})
            elif frames:
                groups.append({"resource-type": ["document"], "load-context": ["top-frame" if frames[0] == "main_frame" else "child-frame"]})
            prio = int(r.get("priority") or 1)
            for u in urls:
                for g in groups:
                    out.append((prio, kind[0], {"trigger": {"url-filter": u, **trig, **g}, "action": {"type": kind[1]}}))
                if act["type"] == "allowAllRequests":   # everything loaded by a page whose URL matches
                    out.append((prio, kind[0], {"trigger": {"url-filter": ".*", "if-top-url": [u]}, "action": {"type": kind[1]}}))
        except (TypeError, ValueError, AttributeError, KeyError):
            skipped += 1
    out.sort(key=lambda x: (x[0], x[1]))
    return out, skipped


def dnr_chunks(rules, size=140000):
    """Split compiled rules into lists WebKit accepts (150k rules). Allow rules only reach their own list, so every list gets them all."""
    allow = [x for x in rules if x[1] == 2]
    block = [x for x in rules if x[1] != 2]
    if not block:
        return []
    room = max(1000, size - len(allow))
    return [[x[2] for x in sorted(block[i:i + room] + allow, key=lambda x: (x[0], x[1]))] + _OWN_PAGES for i in range(0, len(block), room)]


def abp_to_webkit(lines):
    """ABP/uBO filter lines -> (block_rules, exception_rules). Exceptions must go after the blocks in each list."""
    block, allow, hide, unhide = [], [], [], {}
    for line in lines:
        line = line.strip()
        if not line or line[0] in "!#[" and not line.startswith("##"):
            continue
        if not line.isascii():
            continue
        m = re.match(r"^([^#\s]*)#(@?)#(.+)$", line)
        if m:
            doms, exc, sel = m.groups()
            if sel.startswith(("+js", "^", "%")) or re.search(r"(?<!:):(?!(?:%s)(?![a-z-]))[a-z-]+" % "|".join(_SAFE_PSEUDO), re.sub(r"\"[^\"]*\"|'[^']*'|\[[^\]]*\]", "", sel)):
                continue
            if exc:
                unhide.setdefault(sel, []).extend(_domains(doms, ",")[0])
            else:
                hide.append((doms, sel))
            continue
        if re.match(r"^\S*#[?$%]#", line):
            continue
        parts = line.split()
        if len(parts) >= 2 and re.match(r"^(0\.0\.0\.0|127\.0\.0\.1|::1?)$", parts[0]):  # hosts-file format
            line = "||" + parts[1] + "^"
        exc = line.startswith("@@")
        if exc:
            line = line[2:]
        pat, _, opts = line.partition("$") if not line.startswith("/") else (line, "", "")
        if pat.startswith("/") and pat.endswith("/") and len(pat) > 1:
            continue  # regex filter
        trig, types, ok = {"url-filter": _abp_regex(pat)}, [], True
        for o in filter(None, opts.split(",")):
            k, _, v = o.partition("=")
            if k in ("third-party", "3p", "strict3p"):
                trig["load-type"] = ["third-party"]
            elif k in ("~third-party", "first-party", "1p", "strict1p"):
                trig["load-type"] = ["first-party"]
            elif k in ("domain", "from"):
                pos, neg, lost = _domains(v, "|")
                # dropping an entry only narrows a rule that keeps some "only on" domains; otherwise it would widen it
                if pos and neg or not (pos or neg) or (lost and not pos):
                    ok = False
                elif pos:
                    trig["if-domain"] = pos
                else:
                    trig["unless-domain"] = neg
            elif k in _TYPES:
                types.append(_TYPES[k])
            elif k not in _IGNORED_OPTS:
                ok = False  # redirect, removeparam, csp, ~type, badfilter, … — not expressible
        if not ok:
            continue
        if types:
            trig["resource-type"] = sorted(set(types))
        (allow if exc else block).append({"trigger": trig, "action": {"type": "ignore-previous-rules" if exc else "block"}})
    for doms, sel in hide:
        pos, neg, lost = _domains(doms, ",")
        if doms and not pos and (lost or not neg):
            continue
        trig = {"url-filter": ".*"}
        neg = neg + (unhide.get(sel, []) if not pos else [])
        if pos:
            trig["if-domain"] = pos
        elif neg:
            trig["unless-domain"] = sorted(set(neg))
        block.append({"trigger": trig, "action": {"type": "css-display-none", "selector": sel}})
    return block, allow


def popup_file(eid, popup):
    """The file inside the extension that setPopup names, by a path or by the full address getURL gives; "" for none or another site's."""
    popup, own = str(popup or ""), f"chrome-extension://{eid}/"
    if popup.startswith(own): popup = popup[len(own):]
    return "" if "://" in popup.split("?")[0] else popup.lstrip("/")


class PopupBox(Gtk.Box):
    """Exactly as big as asked: a WebKitWebView's natural size is far larger, and a popover would grow to the whole window."""
    size = (320, 200)

    def do_get_preferred_width(self):
        return self.size[0], self.size[0]

    def do_get_preferred_height(self):
        return self.size[1], self.size[1]

    def do_get_preferred_height_for_width(self, w):
        return self.size[1], self.size[1]

    def do_get_preferred_width_for_height(self, h):
        return self.size[0], self.size[0]

    def fix(self, w, h):
        self.size = (w, h); self.queue_resize()


class Extension:
    def __init__(self, mgr, eid, path, meta):
        self.mgr, self.id, self.path, self.meta = mgr, eid, path, meta
        self.token = secrets.token_hex(16)
        self.raw = json.load(open(os.path.join(path, "manifest.json"), encoding="utf-8-sig"))
        self.lang = (os.environ.get("LANG") or "en_US").split(".")[0].replace("_", "-")
        self.messages = self._messages()
        self.manifest = self._localize(self.raw)
        self.bg = None
        self.badge = {}      # tabId or None -> text
        self.badge_color = "#d93025"
        self.title = None
        self.popup = (self.action().get("default_popup") or "").lstrip("/")
        self.tab_popup = {}   # popups an extension chose for single tabs
        self.icon_path = None

    # ---- manifest -----------------------------------------------------------------------------------
    def _messages(self):
        loc = os.path.join(self.path, "_locales")
        if not os.path.isdir(loc):
            return {}
        want = [self.lang.replace("-", "_"), self.lang.split("-")[0], self.raw.get("default_locale") or "en"]
        out = {}
        for l in reversed(want):
            f = os.path.join(loc, l, "messages.json")
            if os.path.isfile(f):
                try:
                    out.update({k.lower(): v for k, v in json.load(open(f, encoding="utf-8-sig")).items()})
                except ValueError:
                    pass
        return out

    def msg(self, s):
        if isinstance(s, str):
            return re.sub(r"__MSG_(\w+)__", lambda m: (self.messages.get(m.group(1).lower()) or {}).get("message", ""), s)
        return s

    def _localize(self, o):
        if isinstance(o, dict):
            return {k: self._localize(v) for k, v in o.items()}
        if isinstance(o, list):
            return [self._localize(v) for v in o]
        return self.msg(o)

    @property
    def name(self):
        return self.manifest.get("name") or self.id

    @property
    def mv(self):
        return int(self.raw.get("manifest_version") or 2)

    def action(self):
        return self.manifest.get("action") or self.manifest.get("browser_action") or self.manifest.get("page_action") or {}

    def has_action(self):
        return "action" in self.manifest or "browser_action" in self.manifest or "page_action" in self.manifest

    def icon_file(self, size=32):
        icons = self.action().get("default_icon") or self.manifest.get("icons") or {}
        if self.icon_path:
            icons = self.icon_path
        if isinstance(icons, str):
            return self.file(icons)
        if isinstance(icons, dict) and icons:
            best = sorted(icons.items(), key=lambda kv: (int(kv[0]) < size, abs(int(kv[0]) - size)))[0][1]
            return self.file(best)
        return None

    def file(self, rel):
        p = os.path.normpath(os.path.join(self.path, str(rel).split("?")[0].split("#")[0].lstrip("/")))
        return p if p.startswith(self.path + os.sep) and os.path.isfile(p) else None

    def permissions(self):
        p = list(self.manifest.get("permissions") or []) + list(self.manifest.get("host_permissions") or [])
        g = self.meta.get("granted") or {}
        p += (g.get("permissions") or []) + (g.get("origins") or [])
        for cs in self.manifest.get("content_scripts") or []:
            p += cs.get("matches") or []
        return p

    def host_patterns(self):
        return [x for x in self.permissions() if x == "<all_urls>" or "://" in x]

    def has_permissions(self, want):
        """chrome.permissions.contains: what the manifest requires plus the optional ones the person allowed."""
        have = set(self.permissions())
        hosts = [x for x in have if x == "<all_urls>" or "://" in x]

        def host_ok(o):
            u = "https://quicksilver.invalid/" if o in ("<all_urls>", "*://*/*") else re.sub(r"/\*$", "/", o.replace("*://", "https://", 1).replace("://*.", "://x.", 1))
            return o in have or any(h in ("<all_urls>", "*://*/*") or match_url(h, u) for h in hosts)
        return all(x in have for x in want.get("permissions") or []) and all(host_ok(o) for o in want.get("origins") or [])

    def cors_allowlist(self):
        out = []
        for p in self.host_patterns():
            out += match_to_webkit(p)
        return sorted(set(out))

    def config(self, ctx, token="", tab_id=None):
        return {"tabId": tab_id, "id": self.id, "token": token, "ctx": ctx, "manifest": self.manifest, "messages": self.messages, "lang": self.lang,
                "firefox": self.meta.get("store") == "firefox"}

    def shim(self, ctx, token="", tab_id=None):
        return self.mgr.api_js.replace("__QS_CONFIG__", json.dumps(self.config(ctx, token, tab_id)))

    @property
    def world(self):
        return "qsext_" + self.id

    def background_kind(self):
        b = self.manifest.get("background") or {}
        if b.get("service_worker"):
            return "sw"
        if b.get("scripts") or b.get("page"):
            return "page"
        return None


class ExtensionManager:
    def __init__(self, app, data_dir, here):
        self.app = app
        self.dir = os.path.join(data_dir, "extensions")
        os.makedirs(self.dir, exist_ok=True)
        self.api_js = open(os.path.join(here, "ext", "api.js"), encoding="utf-8").read()
        self.store_js = open(os.path.join(here, "ext", "store.js"), encoding="utf-8").read()
        self.exts = {}
        self.ports = {}          # pid -> {"a": endpoint, "b": endpoint}
        self.bg_root = None      # first background view; others share its process
        self.toolbars = []       # (window, box)
        self.store_script = WebKit2.UserScript.new_for_world(self.store_js, WebKit2.UserContentInjectedFrames.TOP_FRAME,
                                                             WebKit2.UserScriptInjectionTime.END, "qsstore", STORE_PAGES, None)
        self.take_imports(os.path.join(data_dir, "import"))
        reg = self.registry()
        for eid, meta in reg.items():
            path = os.path.join(self.dir, eid)
            if os.path.isfile(os.path.join(path, "manifest.json")):
                try:
                    self.exts[eid] = Extension(self, eid, path, meta)
                except Exception as e:
                    print("extension", eid, "failed to load:", e)

    def take_imports(self, root):
        """Extensions and preferences from Quicksilver on Windows or macOS, left in data/import/<win|mac> by Mercury's setup."""
        for fam in ("win", "mac"):
            src = os.path.join(root, fam)
            if not os.path.isdir(src):
                continue
            try:
                theirs = json.load(open(os.path.join(src, "extensions.json"), encoding="utf-8"))
            except (OSError, ValueError):
                theirs = {}
            reg, left = self.registry(), []
            for eid, r in (theirs.items() if isinstance(theirs, dict) else []):
                if not re.fullmatch(r"[a-p]{32}", eid) or not isinstance(r, dict) or eid in reg:
                    continue
                parts = re.split(r"[\\/]+", str(r.get("path") or ""))
                at = max((i for i, x in enumerate(parts) if x in ("extensions", "Extensions")), default=-1)
                folder = os.path.join(src, *parts[at:]) if 0 <= at < len(parts) - 1 else ""
                if not folder or not os.path.realpath(folder).startswith(os.path.realpath(src) + os.sep) or not os.path.isfile(os.path.join(folder, "manifest.json")):
                    left.append(str(r.get("path") or eid))
                    continue
                dest = os.path.join(self.dir, eid)
                shutil.rmtree(dest, ignore_errors=True)
                shutil.copytree(folder, dest, symlinks=False)
                reg[eid] = {"enabled": r.get("enabled", True) is not False, "source": "", "store": "folder", "installed": time.time()}
                try:
                    st = json.load(open(os.path.join(src, "extstore", eid + ".json"), encoding="utf-8"))
                    if isinstance(st, dict) and not self.app.store.kv_get("extstore:" + eid):
                        self.app.store.kv_set("extstore:" + eid, {k: v for k, v in st.items() if k in ("local", "sync") and isinstance(v, dict)})
                except (OSError, ValueError):
                    pass
            self.app.store.kv_set("extensions", reg)
            try:
                theirs = json.load(open(os.path.join(src, "prefs.json"), encoding="utf-8"))
                p = self.app.store.kv_get("prefs", {}) or {}
                if isinstance(theirs, dict) and isinstance(theirs.get("engine"), str) and "engine" not in p:
                    p["engine"] = theirs["engine"]
                    self.app.store.kv_set("prefs", p)
            except (OSError, ValueError):
                pass
            if left:
                print("import: extensions loaded from folders outside Quicksilver's data weren't carried:", ", ".join(left))
            shutil.rmtree(src, ignore_errors=True)

    # ---- registry -----------------------------------------------------------------------------------
    def registry(self):
        return self.app.store.kv_get("extensions") or {}

    def _save(self):
        self.app.store.kv_set("extensions", {e.id: e.meta for e in self.exts.values()})

    def enabled(self):
        return [e for e in self.exts.values() if e.meta.get("enabled", True)]

    def get(self, eid):
        return self.exts.get(eid)

    def describe(self, e):
        return {"id": e.id, "name": e.name, "version": e.manifest.get("version", ""), "description": e.manifest.get("description", ""),
                "enabled": e.meta.get("enabled", True), "source": e.meta.get("source", ""), "store": e.meta.get("store", "file"),
                "mv": e.mv, "icon": f"chrome-extension://{e.id}/__qs/icon" if e.icon_file(64) else None,
                "options": bool(self.options_page(e)), "permissions": self.permission_lines(e)[0], "warnings": self.permission_lines(e)[1]}

    def list(self):
        return sorted((self.describe(e) for e in self.exts.values()), key=lambda d: d["name"].lower())

    def options_page(self, e):
        o = (e.manifest.get("options_ui") or {}).get("page") or e.manifest.get("options_page")
        return o.lstrip("/") if o else None

    def permission_lines(self, e):
        lines, warn = [], []
        hosts = e.host_patterns()
        if "<all_urls>" in hosts or any(h.split("://")[-1].startswith("*/") or h.startswith("*://*/") for h in hosts):
            lines.append(PERMISSION_TEXT["<all_urls>"])
        elif hosts:
            names = sorted({(urllib.parse.urlsplit(h.replace("*.", "x.")).hostname or h).replace("x.", "") for h in hosts})
            lines.append("Read and change your data on " + ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else ""))
        for p in e.manifest.get("permissions") or []:
            if p in PERMISSION_TEXT and PERMISSION_TEXT[p] not in lines and p != "<all_urls>":
                lines.append(PERMISSION_TEXT[p])
        for k, why in UNSUPPORTED.items():
            if k in (e.manifest.get("permissions") or []) or k in e.manifest:
                warn.append(why)
        return lines, warn

    # ---- install ------------------------------------------------------------------------------------
    @staticmethod
    def store_for(url):
        for kind, rx in STORES:
            m = rx.match(url or "")
            if m:
                return kind, m.group(1)
        return None, None

    def _download(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_PACKAGE + 1)
        if len(data) > MAX_PACKAGE:
            raise ValueError("Extension is too large")
        return data

    def fetch_package(self, url):
        """Runs in a worker thread. Returns (zip_bytes, chrome_id_or_None, source_url, store)."""
        kind, key = self.store_for(url)
        if kind == "chrome":
            crx = self._download("https://clients2.google.com/service/update2/crx?response=redirect&prodversion=143.0.0.0"
                                 "&acceptformat=crx2,crx3&x=id%3D" + key + "%26uc")
            return crx_to_zip(crx), key, url, "chrome"
        if kind == "edge":
            crx = self._download("https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect&prodversion=143.0"
                                 "&x=id%3D" + key + "%26installsource%3Dondemand%26uc")
            return crx_to_zip(crx), key, url, "edge"
        if kind == "firefox":
            info = json.loads(self._download("https://addons.mozilla.org/api/v5/addons/addon/" + urllib.parse.quote(key) + "/"))
            f = (info.get("current_version") or {}).get("file") or {}
            if not f.get("url"):
                raise ValueError("This add-on has no downloadable version")
            return crx_to_zip(self._download(f["url"])), None, url, "firefox"
        if url.startswith("file://") or os.path.exists(url):
            path = urllib.parse.unquote(urllib.parse.urlsplit(url).path) if url.startswith("file://") else url
            if os.path.isdir(path):
                if not os.path.isfile(os.path.join(path, "manifest.json")):   # a download of a project often keeps the extension one folder down
                    inner = [d for d in sorted(os.listdir(path)) if os.path.isfile(os.path.join(path, d, "manifest.json"))]
                    if len(inner) != 1:
                        raise ValueError("That folder has no manifest.json. Pick the folder the extension's manifest.json is in.")
                    path = os.path.join(path, inner[0])
                return path, None, url, "folder"
            return crx_to_zip(open(path, "rb").read()), None, url, "file"
        if url.startswith("https://"):
            return crx_to_zip(self._download(url)), None, url, "web"
        raise ValueError("Not an extension page or file")

    @staticmethod
    def _read_manifest(pkg):
        if isinstance(pkg, str):
            return json.load(open(os.path.join(pkg, "manifest.json"), encoding="utf-8-sig"))
        with zipfile.ZipFile(io.BytesIO(pkg)) as z:
            return json.loads(z.read("manifest.json").decode("utf-8-sig"))

    def preview(self, pkg, cid):
        """Manifest + a would-be id, for the confirmation dialog (before anything is written)."""
        raw = self._read_manifest(pkg)
        eid = self._id_for(raw, cid)
        return raw, eid

    @staticmethod
    def _id_for(raw, cid):
        if cid:
            return cid
        if raw.get("key"):
            try:
                return chrome_id_from_key(raw["key"])
            except Exception:
                pass
        gecko = ((raw.get("browser_specific_settings") or raw.get("applications") or {}).get("gecko") or {}).get("id")
        return _letters(hashlib.sha256((gecko or raw.get("name", "") + raw.get("version", "")).encode()).hexdigest())

    def install_package(self, pkg, cid, source, store):
        raw = self._read_manifest(pkg)
        eid = self._id_for(raw, cid)
        dest = os.path.join(self.dir, eid)
        tmp = dest + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        if isinstance(pkg, str):
            shutil.copytree(pkg, tmp)
        else:
            with zipfile.ZipFile(io.BytesIO(pkg)) as z:
                total = 0
                for info in z.infolist():
                    name = info.filename
                    if info.is_dir() or name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                        continue
                    total += info.file_size
                    if total > 4 * MAX_PACKAGE:
                        raise ValueError("Extension unpacks too large")
                    out = os.path.join(tmp, name)
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    with z.open(info) as src, open(out, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        if not os.path.isfile(os.path.join(tmp, "manifest.json")):
            raise ValueError("Package has no manifest.json")
        old = self.exts.pop(eid, None)
        if old:
            self.stop_background(old)
        shutil.rmtree(dest, ignore_errors=True)
        os.rename(tmp, dest)
        meta = {"enabled": True, "source": source, "store": store, "installed": time.time()}
        e = Extension(self, eid, dest, meta)
        self.exts[eid] = e
        self._save()
        self.refresh_all(e, installed=not old)
        return e

    def install_from_url(self, url, parent=None, done=None, confirm=True):
        """Download (worker thread) -> confirm (main thread) -> install. done(ext_or_None, error_or_None)."""
        done = done or (lambda e, err: None)

        def work():
            return self.fetch_package(url)

        def fetched(res, err):
            if err:
                done(None, err); return
            pkg, cid, source, store = res
            try:
                raw, eid = self.preview(pkg, cid)
            except Exception as ex:
                done(None, ex); return
            if confirm and not self.confirm_dialog(parent, raw, pkg):
                done(None, None); return
            try:
                e = self.install_package(pkg, cid, source, store)
            except Exception as ex:
                done(None, ex); return
            notify(self.app, f"Added “{e.name}”", "Its button is in the toolbar. Manage it in Extensions.")
            done(e, None)
        in_thread(work, fetched)

    def confirm_dialog(self, parent, raw, pkg):
        # localized name from the package for the prompt
        name = raw.get("name", "this extension")
        if name.startswith("__MSG_"):
            name = raw.get("short_name") or name
            try:
                key = re.match(r"__MSG_(\w+)__", name)
                if key and not isinstance(pkg, str):
                    with zipfile.ZipFile(io.BytesIO(pkg)) as z:
                        loc = raw.get("default_locale", "en")
                        msgs = {k.lower(): v for k, v in json.loads(z.read(f"_locales/{loc}/messages.json").decode("utf-8-sig")).items()}
                        name = msgs.get(key.group(1).lower(), {}).get("message", name)
            except Exception:
                pass
        fake = type("M", (), {})()
        fake.manifest = raw
        fake.host_patterns = lambda: [x for x in (raw.get("permissions") or []) + (raw.get("host_permissions") or []) +
                                      sum([cs.get("matches") or [] for cs in raw.get("content_scripts") or []], []) if x == "<all_urls>" or "://" in x]
        lines, warn = self.permission_lines(fake)
        d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
                              text=f"Add “{name}”?")
        body = ("It can:\n• " + "\n• ".join(lines)) if lines else "It doesn't need any special permissions."
        if warn:
            body += "\n\nNot supported in Quicksilver yet, so parts may not work: " + ", ".join(warn) + "."
        d.format_secondary_text(body)
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        d.add_button("Add extension", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")
        d.set_default_response(Gtk.ResponseType.OK)
        ok = d.run() == Gtk.ResponseType.OK
        d.destroy()
        return ok

    def remove(self, eid):
        e = self.exts.pop(eid, None)
        if not e:
            return
        self.stop_background(e)
        self.app.store.kv_remove("extstore:" + eid)
        shutil.rmtree(e.path, ignore_errors=True)
        self._save()
        self.refresh_all(e)

    def set_enabled(self, eid, on):
        e = self.exts.get(eid)
        if not e:
            return
        e.meta["enabled"] = bool(on)
        self._save()
        if not on:
            self.stop_background(e)
        self.refresh_all(e)

    # ---- serving chrome-extension:// ----------------------------------------------------------------
    def serve(self, req):
        u = urllib.parse.urlsplit(req.get_uri())
        e = self.exts.get(u.netloc)
        path = urllib.parse.unquote(u.path).lstrip("/")

        def fail():
            req.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "Not found", Gio.IOErrorEnum.NOT_FOUND))
        if not e:
            return fail()
        if path == "__qs/api.js":
            return self._finish(req, e.shim(self._ctx_for(req), tab_id=getattr(req.get_web_view(), "devtools_tab", None)).encode(), "text/javascript")
        if path == "__qs/icon":
            f = e.icon_file(64)
            return self._finish(req, open(f, "rb").read(), self._ctype(f)) if f else fail()
        if path == "_generated_background_page.html":
            return self._finish(req, self.background_html(e).encode(), "text/html")
        f = e.file(path or "index.html")
        if not f:
            return fail()
        data = open(f, "rb").read()
        ct = self._ctype(f)
        if ct == "text/html":
            data = self.inject_api(data)
        self._finish(req, data, ct)

    def _ctx_for(self, req):
        v = req.get_web_view()
        if v is not None and self.bg_view_ext(v):
            return "background"
        if getattr(v, "devtools_tab", None):
            return "devtools"
        return "page"

    @staticmethod
    def _ctype(f):
        return {".html": "text/html", ".htm": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
                ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp", ".ico": "image/x-icon", ".woff": "font/woff", ".woff2": "font/woff2",
                ".ttf": "font/ttf", ".otf": "font/otf", ".wasm": "application/wasm", ".txt": "text/plain", ".map": "application/json",
                ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav", ".mp4": "video/mp4", ".webm": "video/webm"}.get(
            os.path.splitext(f)[1].lower(), "application/octet-stream")

    @staticmethod
    def _finish(req, data, ctype):
        resp = WebKit2.URISchemeResponse.new(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)), len(data))
        resp.set_content_type(ctype)
        h = Soup.MessageHeaders.new(Soup.MessageHeadersType.RESPONSE)   # WebAssembly.instantiateStreaming reads the header itself
        h.append("Content-Type", ctype)
        resp.set_http_headers(h)
        req.finish_with_response(resp)

    @staticmethod
    def inject_api(data):
        tag = b'<script src="/__qs/api.js"></script>'
        m = re.search(rb"<head[^>]*>", data, re.I) or re.search(rb"<html[^>]*>", data, re.I) or re.search(rb"<!doctype[^>]*>", data, re.I)
        return data[:m.end()] + tag + data[m.end():] if m else tag + data

    def background_html(self, e):
        b = e.manifest.get("background") or {}
        if b.get("page"):
            f = e.file(b["page"])
            return self.inject_api(open(f, "rb").read()).decode("utf-8", "replace") if f else "<!doctype html>"
        tags = ['<!doctype html><html><head><meta charset="utf-8"><script src="/__qs/api.js"></script>']
        if b.get("service_worker"):
            t = ' type="module"' if b.get("type") == "module" else ""
            tags.append(f'<script{t} src="/{b["service_worker"].lstrip("/")}"></script>')
        for s in b.get("scripts") or []:
            tags.append(f'<script src="/{s.lstrip("/")}"></script>')
        return "".join(tags) + "</head><body></body></html>"

    # ---- content scripts (per tab content manager) --------------------------------------------------
    def attach(self, ucm, tab):
        """Called for every new tab: store button, content scripts, and the message channels."""
        ucm.add_script(self.store_script)
        ucm.register_script_message_handler_with_reply("qsstore", "qsstore")
        ucm.connect("script-message-with-reply-received::qsstore", lambda u, v, r: self._store_msg(tab, v, r) or True)
        ucm.connect("script-message-with-reply-received::qsext", lambda u, v, r: self.message(tab.view, v, r, tab) or True)
        tab.ext_items = {}
        for e in self.enabled():
            self._add_content(ucm, tab, e)

    def _add_content(self, ucm, tab, e):
        items = []
        ucm.register_script_message_handler_with_reply("qsext", e.world)
        for cs in list(e.manifest.get("content_scripts") or []) + [self._as_manifest_cs(x) for x in self.registered_scripts(e)] + list(getattr(e, "page_scripts", {}).values()):
            items += self._add_cs(ucm, e, cs)
        for f in (getattr(e, "filters", None) or []) + getattr(e, "dnr_filters", []):
            ucm.add_filter(f); items.append(("filter", f))
        tab.ext_items[e.id] = items

    def _add_cs(self, ucm, e, cs):
        """One content-script entry (manifest form; js/css entries are files, or {"code": ...}) -> what was added."""
        allow = sum((match_to_webkit(p) for p in cs.get("matches") or []), [])
        if not allow:
            return []
        items = []
        block = sum((match_to_webkit(p) for p in cs.get("exclude_matches") or []), []) or None
        frames = WebKit2.UserContentInjectedFrames.ALL_FRAMES if cs.get("all_frames") else WebKit2.UserContentInjectedFrames.TOP_FRAME
        when = WebKit2.UserScriptInjectionTime.START if cs.get("run_at") == "document_start" else WebKit2.UserScriptInjectionTime.END
        main = cs.get("world") == "MAIN"

        def text(x):
            f = e.file(x) if isinstance(x, str) else None
            return x.get("code") if isinstance(x, dict) else open(f, encoding="utf-8", errors="replace").read() if f else None
        for css in cs.get("css") or []:
            t = text(css)
            if t:
                ss = WebKit2.UserStyleSheet.new_for_world(t, frames, WebKit2.UserStyleLevel.USER, e.world, allow, block)
                ucm.add_style_sheet(ss); items.append(("css", ss))
        src = [] if main else [e.shim("content", e.token)]
        for js in cs.get("js") or []:
            t = text(js)
            if t:
                where = f"\n//# sourceURL=chrome-extension://{e.id}/{js.lstrip('/')}" if isinstance(js, str) else ""
                src.append(f"try {{\n{t}\n}} catch (e) {{ console.error('[{e.name}]', e); }}{where}")
        if len(src) > (0 if main else 1):
            body = "\n;\n".join(src)
            sc = WebKit2.UserScript.new(body, frames, when, allow, block) if main else WebKit2.UserScript.new_for_world(body, frames, when, e.world, allow, block)
            ucm.add_script(sc); items.append(("js", sc))
        return items

    # ---- contentScripts.register (Firefox) ----------------------------------------------------------
    def page_script(self, e, o):
        """Lives until unregistered or the background page goes; added on its own so big rule lists aren't reattached."""
        if not hasattr(e, "page_scripts"):
            e.page_scripts = {}
        sid = secrets.token_hex(8)
        entry = lambda xs: [x["file"] if x.get("file") else {"code": x.get("code") or ""} for x in xs or []]
        cs = e.page_scripts[sid] = {"matches": o.get("matches"), "exclude_matches": o.get("excludeMatches"), "js": entry(o.get("js")), "css": entry(o.get("css")),
                                    "all_frames": o.get("allFrames"), "run_at": o.get("runAt"), "world": o.get("world")}
        for tab in self.app.all_tabs():
            if e.id in getattr(tab, "ext_items", {}):
                tab.ext_items[e.id] += [(k, it, sid) for k, it in self._add_cs(tab.view.get_user_content_manager(), e, cs)]
        return sid

    def drop_page_script(self, e, sid):
        if getattr(e, "page_scripts", {}).pop(sid, None) is None:
            return
        for tab in self.app.all_tabs():
            items = getattr(tab, "ext_items", {}).get(e.id)
            for x in [x for x in items or [] if len(x) > 2 and x[2] == sid]:
                ucm = tab.view.get_user_content_manager()
                (ucm.remove_script if x[0] == "js" else ucm.remove_style_sheet)(x[1]); items.remove(x)

    # ---- scripting.registerContentScripts -----------------------------------------------------------
    def registered_scripts(self, e):
        return (e.meta.get("scripts") or []) + getattr(e, "session_scripts", [])

    @staticmethod
    def _as_manifest_cs(x):
        return {"matches": x.get("matches") or [], "exclude_matches": x.get("excludeMatches") or [], "js": x.get("js") or [], "css": x.get("css") or [],
                "all_frames": x.get("allFrames"), "run_at": x.get("runAt") or "document_idle", "world": x.get("world") or "ISOLATED"}

    def set_registered_scripts(self, e, scripts):
        e.meta["scripts"] = [x for x in scripts if x.get("persistAcrossSessions", True)]
        e.session_scripts = [x for x in scripts if not x.get("persistAcrossSessions", True)]
        self._save()
        self.refresh_content(e)

    def refresh_content(self, e):
        """Re-add an extension's content scripts and rules to every tab; pages pick them up on their next load."""
        for tab in self.app.all_tabs():
            if getattr(tab, "ext_items", None) is None or tab.win.private:
                continue
            ucm = tab.view.get_user_content_manager()
            self._remove_content(ucm, tab, e.id)
            if e.id in self.exts and e.meta.get("enabled", True):
                self._add_content(ucm, tab, e)

    # ---- declarativeNetRequest ----------------------------------------------------------------------
    def dnr_rulesets(self, e):
        return (e.manifest.get("declarative_net_request") or {}).get("rule_resources") or []

    def dnr_enabled(self, e):
        if "dnr_enabled" in e.meta:
            return e.meta["dnr_enabled"]
        return [r["id"] for r in self.dnr_rulesets(e) if r.get("enabled")]

    def load_dnr(self, e):
        """Compile the extension's enabled static, dynamic and session rules into one content-blocker list."""
        files = [e.file(r.get("path") or "") for r in self.dnr_rulesets(e) if r.get("id") in self.dnr_enabled(e)]
        dyn = (e.meta.get("dnr_dynamic") or []) + getattr(e, "dnr_session", [])
        if not any(files) and not dyn:
            e.dnr_key = None
            if getattr(e, "dnr_filters", None):
                e.dnr_filters = []; self.refresh_content(e)
            return
        h = hashlib.sha256(json.dumps([e.manifest.get("version"), self.dnr_enabled(e), dyn], sort_keys=True).encode()).hexdigest()[:16]
        key = f"dnr2-{e.id}-{h}"
        if getattr(e, "dnr_key", None) == key:
            return
        e.dnr_key = key
        store = WebKit2.UserContentFilterStore.new(os.path.join(self.dir, ".filters"))

        def attach(fs):
            if e.dnr_key == key:
                e.dnr_filters = fs; self.refresh_content(e)

        def work():
            rules = []
            for f in files:
                if f:
                    rules += json.load(open(f, encoding="utf-8"))
            out, skipped = dnr_to_webkit(rules + dyn)
            return [json.dumps(c).encode() for c in dnr_chunks(out)], len(out), skipped

        def compiled(res, err):
            if err or not res:
                print(f"[ext] {e.name}: network rules failed:", err, flush=True); return
            chunks, n, skipped = res
            print(f"[ext] {e.name}: {n} network rules in {len(chunks)} list(s), {skipped} skipped", flush=True)
            done = []

            def saved(st, r, *_):
                try:
                    done.append(st.save_finish(r))
                except GLib.Error as ex:
                    print(f"[ext] {e.name}: WebKit rejected its network rules:", ex.message, flush=True); done.append(None)
                if len(done) == len(chunks):
                    attach([f for f in done if f])
            for i, c in enumerate(chunks):
                store.save(f"{key}-{i}of{len(chunks)}", GLib.Bytes.new(c), None, saved, None)
            if not chunks:
                attach([])

        def cached(st, r, *_):
            names = sorted(x for x in st.fetch_identifiers_finish(r) or [] if x.startswith(key + "-"))
            if not names or len(names) != int(names[0].rsplit("of", 1)[1]):
                return in_thread(work, compiled)
            got = []

            def loaded(st, r, *_):
                try:
                    got.append(st.load_finish(r))
                except GLib.Error:
                    got.append(None)
                if len(got) == len(names):
                    attach(got) if all(got) else in_thread(work, compiled)
            for x in names:
                st.load(x, None, loaded, None)
        store.fetch_identifiers(None, cached, None)

    def dnr_api(self, e, op, a, ok, fail):
        A = lambda i, d=None: a[i] if len(a) > i and a[i] is not None else d
        if op == "getEnabledRulesets":
            return ok(self.dnr_enabled(e))
        if op == "updateEnabledRulesets":
            o, known = A(0, {}), {r["id"] for r in self.dnr_rulesets(e)}
            bad = [i for i in (o.get("enableRulesetIds") or []) + (o.get("disableRulesetIds") or []) if i not in known]
            if bad:
                return fail(f"Invalid ruleset id: {bad[0]}.")
            on = [i for i in self.dnr_enabled(e) if i not in (o.get("disableRulesetIds") or [])]
            e.meta["dnr_enabled"] = on + [i for i in o.get("enableRulesetIds") or [] if i not in on]
            self._save(); self.load_dnr(e); return ok(None)
        if op in ("getDynamicRules", "getSessionRules"):
            rules = e.meta.get("dnr_dynamic") or [] if op == "getDynamicRules" else getattr(e, "dnr_session", [])
            ids = (A(0, {}) or {}).get("ruleIds")
            return ok([r for r in rules if ids is None or r.get("id") in ids])
        if op in ("updateDynamicRules", "updateSessionRules"):
            o = A(0, {})
            cur = e.meta.get("dnr_dynamic") or [] if op == "updateDynamicRules" else getattr(e, "dnr_session", [])
            gone = set(o.get("removeRuleIds") or [])
            cur = [r for r in cur if r.get("id") not in gone]
            ids = {r.get("id") for r in cur}
            for r in o.get("addRules") or []:
                if not isinstance(r.get("id"), int) or r["id"] < 1:
                    return fail("Rule with id %s: invalid id." % r.get("id"))
                if r["id"] in ids:
                    return fail("Rule with id %d does not have a unique ID." % r["id"])
                if (r.get("action") or {}).get("type") not in ("block", "allow", "allowAllRequests", "upgradeScheme", "redirect", "modifyHeaders"):
                    return fail("Rule with id %d is invalid: action type." % r["id"])
                rx = (r.get("condition") or {}).get("regexFilter")
                if rx is not None and not dnr_regex_ok(rx):
                    return fail("Rule with id %d specified a more complex regex than allowed as part of the \"regexFilter\" key." % r["id"])
                ids.add(r["id"]); cur.append(r)
            if op == "updateDynamicRules":
                e.meta["dnr_dynamic"] = cur; self._save()
            else:
                e.dnr_session = cur
            self.load_dnr(e); return ok(None)
        if op == "isRegexSupported":
            good = dnr_regex_ok((A(0, {}) or {}).get("regex"))
            return ok({"isSupported": good} if good else {"isSupported": False, "reason": "syntaxError"})
        if op == "getAvailableStaticRuleCount":
            return ok(30000)
        if op == "getMatchedRules":
            return ok({"rulesMatchedInfo": []})
        if op == "testMatchOutcome":
            return ok({"matchedRules": []})
        if op == "setExtensionActionOptions":
            return ok(None)
        fail(f"declarativeNetRequest.{op} is not supported in Quicksilver yet")

    # ---- chrome.cookies -----------------------------------------------------------------------------
    SAMESITE = {Soup.SameSitePolicy.NONE: "no_restriction", Soup.SameSitePolicy.LAX: "lax", Soup.SameSitePolicy.STRICT: "strict"}

    def cookie_manager(self):
        return self.app.context.get_website_data_manager().get_cookie_manager()

    def cookie_dict(self, c):
        x, d = c.get_expires(), c.get_domain() or ""
        out = {"name": c.get_name(), "value": c.get_value() or "", "domain": d, "hostOnly": not d.startswith("."), "path": c.get_path() or "/", "secure": c.get_secure(),
               "httpOnly": c.get_http_only(), "sameSite": self.SAMESITE.get(c.get_same_site_policy(), "unspecified"), "session": x is None, "storeId": "0"}
        if x is not None:
            out["expirationDate"] = x.to_unix()
        return out

    def cookies_seen(self, e, d):
        return any(match_url(p, ("https://" if d["secure"] else "http://") + d["domain"].lstrip(".") + d["path"]) for p in e.host_patterns())

    def all_cookies(self, done):
        def got(m, r, *_):
            try:
                done([(c, self.cookie_dict(c)) for c in m.get_all_cookies_finish(r) or []], None)
            except GLib.Error as ex:
                done(None, ex.message)
        self.cookie_manager().get_all_cookies(None, got, None)

    @staticmethod
    def cookie_matches(d, q):
        if q.get("url"):
            u = urllib.parse.urlsplit(q["url"]); h, dom, path = u.hostname or "", d["domain"].lstrip("."), u.path or "/"
            if not (h == dom or (not d["hostOnly"] and h.endswith("." + dom))) or (d["secure"] and u.scheme != "https"):
                return False
            if not (path == d["path"] or path.startswith(d["path"].rstrip("/") + "/")):
                return False
        if q.get("domain"):
            want, dom = q["domain"].lstrip("."), d["domain"].lstrip(".")
            if not (dom == want or dom.endswith("." + want)):
                return False
        return all(q.get(k) is None or d[k] == q[k] for k in ("name", "path", "secure", "session"))

    def cookies_api(self, e, op, q, ok, fail):
        if "cookies" not in e.permissions():
            return fail("The cookies permission is required.")
        if op == "getAllCookieStores":
            return ok([{"id": "0", "tabIds": [id(t) for t in self.app.all_tabs() if not t.win.private]}])
        if op in ("get", "set", "remove"):
            if not any(match_url(p, q.get("url") or "") for p in e.host_patterns()):
                return fail(f"No host permissions for cookies at url: \"{q.get('url')}\".")
        if op == "set":
            u = urllib.parse.urlsplit(q["url"]); dom = q.get("domain")
            c = Soup.Cookie.new(q.get("name") or "", q.get("value") or "", "." + dom.lstrip(".") if dom else u.hostname, q.get("path") or "/", -1)
            c.set_secure(bool(q.get("secure"))); c.set_http_only(bool(q.get("httpOnly")))
            c.set_same_site_policy({v: k for k, v in self.SAMESITE.items()}.get(q.get("sameSite"), Soup.SameSitePolicy.LAX))
            if q.get("expirationDate"):
                c.set_expires(GLib.DateTime.new_from_unix_utc(int(q["expirationDate"])))

            def added(m, r, *_):
                try:
                    m.add_cookie_finish(r); ok(self.cookie_dict(c))
                except GLib.Error as ex:
                    fail(ex.message)
            return self.cookie_manager().add_cookie(c, None, added, None)

        def listed(cs, err):
            if err:
                return fail(err)
            hit = [(c, d) for c, d in cs if self.cookie_matches(d, q) and self.cookies_seen(e, d)]
            hit.sort(key=lambda x: -len(x[1]["path"]))
            if op == "getAll":
                return ok([d for _, d in hit])
            if op == "get":
                return ok(hit[0][1] if hit else None)
            if not hit:
                return ok(None)

            def gone(m, r, *_):
                try:
                    m.delete_cookie_finish(r); ok({"url": q["url"], "name": q["name"], "storeId": "0"})
                except GLib.Error as ex:
                    fail(ex.message)
            self.cookie_manager().delete_cookie(hit[0][0], None, gone, None)
        if op not in ("get", "getAll", "remove"):
            return fail(f"cookies.{op} is not supported in Quicksilver yet")
        self.all_cookies(listed)

    def net_fetch(self, e, url, method, headers, body, ok, fail):
        """A request from an extension page with the person's cookies, for hosts the extension has access to."""
        hosts = e.host_patterns()
        if not any(match_url(p, url) for p in hosts):
            return ok({"denied": True})

        def listed(cs, err):
            if err:
                return fail(err)
            ses, jar = Soup.Session(timeout=60), Soup.CookieJar()
            key = lambda c: (c.get_name(), c.get_domain(), c.get_path(), c.get_value())
            had = set()
            for c, d in cs:
                if self.cookies_seen(e, d):
                    had.add(key(c)); jar.add_cookie(c.copy())
            ses.add_feature(jar)
            msg = Soup.Message.new(method, url)
            if msg is None:
                return fail("Failed to fetch")
            msg.set_first_party(msg.get_uri()); msg.set_site_for_cookies(msg.get_uri())
            h = msg.get_request_headers()
            h.replace("User-Agent", self.page_settings(e).get_user_agent())
            if method not in ("GET", "HEAD"):
                h.replace("Origin", f"chrome-extension://{e.id}")
            ct = None
            for k, v in headers:
                if k.lower() == "content-type":
                    ct = v
                elif k.lower() not in ("cookie", "host", "origin", "content-length", "accept-encoding", "user-agent"):
                    h.replace(k, v)
            if body is not None:
                msg.set_request_body_from_bytes(ct, GLib.Bytes.new(base64.b64decode(body)))

            def answered(x, r, *_):
                try:
                    data = x.send_and_read_finish(r).get_data() or b""
                except GLib.Error as ex:
                    return fail(ex.message)
                for c in jar.all_cookies():
                    if key(c) not in had:
                        self.cookie_manager().add_cookie(c, None, None, None)
                out = []
                msg.get_response_headers().foreach(lambda k, v, *_: out.append([k, v]))
                ok({"status": msg.get_status(), "statusText": msg.get_reason_phrase() or "", "url": msg.get_uri().to_string(), "headers": out, "body": base64.b64encode(data).decode()})
            ses.send_and_read_async(msg, GLib.PRIORITY_DEFAULT, None, answered, None)
        self.all_cookies(listed)

    def watch_cookies(self):
        """WebKit only says that some cookie changed; chrome.cookies.onChanged needs which one, so compare with the last look."""
        if getattr(self, "cookie_watch", None) or not any("cookies" in e.permissions() for e in self.enabled()):
            return
        st = self.cookie_watch = {"seen": None, "timer": 0}
        key = lambda d: (d["domain"], d["path"], d["name"])

        def look():
            st["timer"] = 0

            def listed(cs, err):
                if err:
                    return
                now, old = {key(d): d for _, d in cs}, st["seen"]
                st["seen"] = now
                if old is None:
                    return
                out = [{"removed": True, "cookie": d, "cause": "explicit"} for k, d in old.items() if k not in now] + \
                    [{"removed": False, "cookie": d, "cause": "explicit"} for k, d in now.items() if old.get(k) != d]
                for e in self.enabled():
                    if "cookies" in e.permissions():
                        for c in out:
                            if self.cookies_seen(e, c["cookie"]):
                                self.emit_ext(e, "cookies.onChanged", [c])
            self.all_cookies(listed)
            return False

        def changed(*_):
            if not st["timer"]:
                st["timer"] = GLib.timeout_add(300, look)
        self.cookie_manager().connect("changed", changed)
        look()

    # ---- chrome.permissions -------------------------------------------------------------------------
    def request_permissions(self, e, want, ok, fail):
        want = {k: [x for x in want.get(k) or [] if isinstance(x, str)] for k in ("permissions", "origins")}
        if e.has_permissions(want):
            return ok(True)
        opt = (e.manifest.get("optional_permissions") or []) + (e.manifest.get("optional_host_permissions") or []) + e.permissions()
        for x in want["permissions"]:
            if x not in opt:
                return fail(f"Optional permissions must be listed in extension manifest: {x}")
        hosts = [x for x in opt if x == "<all_urls>" or "://" in x]
        if want["origins"] and not hosts:
            return fail("Only permissions specified in the manifest may be requested.")
        fake = type("M", (), {"manifest": {"permissions": want["permissions"]}, "host_patterns": lambda s: want["origins"]})()
        lines, _ = self.permission_lines(fake)
        d = Gtk.MessageDialog(transient_for=self.app.get_active_window(), modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
                              text=f"Give “{e.name}” more access?")
        d.format_secondary_text("It would like to:\n• " + "\n• ".join(lines or want["permissions"]))
        d.add_button("Don't allow", Gtk.ResponseType.CANCEL)
        d.add_button("Allow", Gtk.ResponseType.OK).get_style_context().add_class("suggested-action")

        def answered(dlg, r):
            dlg.destroy()
            if r != Gtk.ResponseType.OK or e.id not in self.exts:
                return ok(False)
            g = e.meta.get("granted") or {}
            e.meta["granted"] = {k: sorted(set((g.get(k) or []) + want[k])) for k in want}
            self._save(); self.apply_hosts(e); ok(True)
            self.emit_ext(e, "permissions.onAdded", [want])
        d.connect("response", answered)
        d.show_all()

    def apply_hosts(self, e):
        for v in ([e.bg] if e.bg is not None else []) + self.ext_pages(e):
            v.set_cors_allowlist(e.cors_allowlist() or None)

    # ---- chrome.privacy -----------------------------------------------------------------------------
    PRIVACY_WEBKIT = {"websites.hyperlinkAuditingEnabled": "enable-hyperlink-auditing", "network.networkPredictionEnabled": "enable-dns-prefetching"}
    PRIVACY_DEFAULTS = {"network.webRTCIPHandlingPolicy": "default", "websites.thirdPartyCookiesAllowed": True, "websites.referrersEnabled": True,
                        "websites.doNotTrackEnabled": False, "websites.protectedContentEnabled": True, "websites.hyperlinkAuditingEnabled": False,
                        "network.networkPredictionEnabled": False, "services.passwordSavingEnabled": True, "services.autofillEnabled": True,
                        "services.autofillAddressEnabled": True, "services.autofillCreditCardEnabled": False, "services.searchSuggestEnabled": True}

    def _load_privacy(self):
        if not hasattr(self, "privacy"):
            self.privacy = dict(self.app.store.kv_get("extprivacy") or {})

    def _save_privacy(self):
        self.app.store.kv_set("extprivacy", self.privacy)

    def saves_passwords(self):
        """False while an enabled extension (a password manager) has switched Quicksilver's own password saving off."""
        self._load_privacy()
        o = self.privacy.get("services.passwordSavingEnabled")
        return not (o and o[1] is False and o[0] in self.exts and self.exts[o[0]].meta.get("enabled", True))

    def privacy_api(self, e, op, key, value, ok):
        self._load_privacy()
        owner = self.privacy.get(key)
        if owner and (owner[0] not in self.exts or not self.exts[owner[0]].meta.get("enabled", True)):
            owner = None
        if op == "get":
            if owner:
                return ok({"value": owner[1], "levelOfControl": "controlled_by_this_extension" if owner[0] == e.id else "controlled_by_other_extensions"})
            prop = self.PRIVACY_WEBKIT.get(key)
            v = self.app.web_settings.get_property(prop) if prop else self.app.prefs["save_passwords"] if key == "services.passwordSavingEnabled" else self.PRIVACY_DEFAULTS.get(key, False)
            return ok({"value": v, "levelOfControl": "controllable_by_this_extension"})
        if op == "set":
            self.privacy[key] = (e.id, value)
        elif owner and owner[0] == e.id:
            del self.privacy[key]
        self._save_privacy()
        prop = self.PRIVACY_WEBKIT.get(key)
        if prop:
            v = self.privacy[key][1] if key in self.privacy else self.PRIVACY_DEFAULTS[key]
            for s in {id(x): x for x in (self.app.web_settings, getattr(self.app, "chrome_settings", None)) if x}.values():
                s.set_property(prop, bool(v))
        ok(None)

    def _remove_content(self, ucm, tab, eid):
        for kind, it, *_ in getattr(tab, "ext_items", {}).pop(eid, []):
            {"js": ucm.remove_script, "css": ucm.remove_style_sheet, "filter": ucm.remove_filter}[kind](it)

    def refresh_all(self, e, installed=False):
        on = e.id in self.exts and e.meta.get("enabled", True)
        for tab in self.app.all_tabs():
            if getattr(tab, "ext_items", None) is None or tab.win.private:
                continue
            ucm = tab.view.get_user_content_manager()
            self._remove_content(ucm, tab, e.id)
            if on:
                self._add_content(ucm, tab, self.exts[e.id])
        if on:
            self.start_background(self.exts[e.id], installed=installed)
            self.load_filters(self.exts[e.id])
            self.load_dnr(self.exts[e.id])
        self.refresh_toolbars()
        self.app.emit("extensions", [])

    # ---- background pages ---------------------------------------------------------------------------
    def start_all(self):
        for e in self.enabled():
            self.start_background(e)
            self.load_filters(e)
            self.load_dnr(e)

    def filter_lists(self, e):
        """Default-on filter lists bundled with a uBO-style extension (assets/assets.json), in order."""
        f = e.file("assets/assets.json")
        if not f:
            return []
        out = []
        for k, v in json.load(open(f, encoding="utf-8")).items():
            if v.get("content") != "filters" or v.get("off"):
                continue
            urls = v.get("contentURL"); urls = [urls] if isinstance(urls, str) else urls or []
            local = next((e.file(u) for u in urls if u.startswith("assets/") and e.file(u)), None)
            if local:
                out.append((k, local))
        return out

    def load_filters(self, e):
        """Compile (once, cached by WebKit) the extension's filter lists and attach them to every tab."""
        lists = self.filter_lists(e)
        if not lists or getattr(e, "filters_state", None):
            return
        e.filters_state, e.filters = "loading", []
        store = WebKit2.UserContentFilterStore.new(os.path.join(self.dir, ".filters"))
        base = f"ext3-{e.id}-{e.manifest.get('version', '0')}"  # bump ext3 when the converter changes
        MAX = 140000  # WebKit refuses lists over 150k rules

        def attach(filters):
            if not filters or e.id not in self.exts:
                e.filters_state = None; return
            e.filters, e.filters_state = filters, "ready"
            print(f"[ext] {e.name}: {len(filters)} content-blocker list(s) active", flush=True)
            self.refresh_all(e)

        def compiled(chunks, err):
            if err or not chunks:
                print("[ext] filter compile failed:", err, flush=True); e.filters_state = None; return
            # WebKit batches hide selectors into shared CSS rules, so one selector it can't parse disables a whole
            # batch. Ask WebKit's own parser which ones are bad and drop them.
            sels = sorted({r["action"]["selector"] for c in chunks for r in c if r["action"]["type"] == "css-display-none"})
            v = WebKit2.WebView(web_context=self.app.context)

            def checked(bad, ex):
                v.destroy()
                bad = {sels[i] for i in bad or []}
                if ex:
                    print("[ext] selector check failed, keeping all:", ex, flush=True)
                save([[r for r in c if r["action"].get("selector") not in bad] for c in chunks])

            def loaded(view, ev):
                if ev == WebKit2.LoadEvent.FINISHED:
                    self.js(v, "const s = %s, bad = []; for (let i = 0; i < s.length; i++) { try { document.querySelector(s[i]); } catch (e) { bad.push(i); } } return bad;"
                            % json.dumps(sels), None, checked)
            v.connect("load-changed", loaded)
            v.load_html("<!doctype html><html><body></body></html>", "about:blank")

        def save(chunks):
            done = []
            for i, rules in enumerate(chunks):
                def saved(st, r, *_):
                    try:
                        done.append(st.save_finish(r))
                    except GLib.Error as ex:
                        print("[ext] WebKit rejected filter list:", ex.message, flush=True); done.append(None)
                    if len(done) == len(chunks):
                        attach([f for f in done if f])
                store.save(f"{base}-{i}", GLib.Bytes.new(json.dumps(rules).encode()), None, saved, None)

        def work():
            chunks, allow_all = [], []
            for name, path in lists:  # big host-only lists (urlhaus) get their own chunk; the rest share one so exceptions apply
                b, a = abp_to_webkit(open(path, encoding="utf-8", errors="replace"))
                allow_all += a
                if not chunks or len(chunks[-1]) + len(b) > MAX:
                    chunks.append([])
                chunks[-1] += b[:MAX]
            return [c + allow_all[:MAX - len(c)] + _OWN_PAGES for c in chunks if c]

        def try_cache(i=0, got=None):
            got = got or []
            def loaded(st, r, *_):
                try:
                    got.append(st.load_finish(r)); try_cache(i + 1, got)
                except GLib.Error:
                    attach(got) if got else in_thread(work, compiled)
            store.load(f"{base}-{i}", None, loaded, None)
        try_cache()

    def ext_view(self, e, related=None):
        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler_with_reply("qsext", None)
        if related is not None:
            v = WebKit2.WebView(related_view=related, user_content_manager=ucm, settings=self.page_settings(e))
        else:
            v = WebKit2.WebView(web_context=self.app.context, user_content_manager=ucm, settings=self.page_settings(e))
        ucm.connect("script-message-with-reply-received::qsext", lambda u, val, r: self.message(v, val, r, None) or True)
        v.set_cors_allowlist(e.cors_allowlist() or None)
        v.ext_id = e.id
        return v

    def page_settings(self, e):
        """Chrome and Edge extensions pick their code path from navigator.userAgent; WebKit's UA makes them take the Safari one."""
        if e is not None and e.meta.get("store") != "firefox":
            return getattr(self.app, "chrome_settings", None) or self.app.web_settings
        return self.app.web_settings

    def start_background(self, e, installed=False):
        if e.bg is not None or not e.background_kind():
            return
        v = self.ext_view(e, related=self.bg_root)
        if self.bg_root is None:
            self.bg_root = v
        v.is_background = True
        e.page_scripts = {}
        self.watch_cookies()
        e.bg = v
        e.bg_ready = False
        e.bg_queue = []

        def loaded(view, ev):
            if ev == WebKit2.LoadEvent.FINISHED and not e.bg_ready:
                e.bg_ready = True
                reason = "install" if installed else None
                if reason:
                    self.emit_ext(e, "runtime.onInstalled", [{"reason": "install"}], bg_only=True)
                else:
                    self.emit_ext(e, "runtime.onStartup", [], bg_only=True)
                for fn in e.bg_queue:
                    fn()
                e.bg_queue = []
        v.connect("load-changed", loaded)
        v.connect("web-process-terminated", lambda *_: self._bg_crashed(e))
        v.load_uri(f"chrome-extension://{e.id}/_generated_background_page.html")

    def _bg_crashed(self, e):
        if e.bg is not None:
            e.bg = None
            GLib.timeout_add_seconds(2, lambda: (self.start_background(e) if e.id in self.exts and e.meta.get("enabled", True) else None, False)[1])

    def stop_background(self, e):
        if e.bg is not None:
            if e.bg is self.bg_root:
                self.bg_root = next((x.bg for x in self.exts.values() if x.bg is not None and x is not e), None)
            v, e.bg = e.bg, None
            v.try_close()
            GLib.timeout_add_seconds(1, lambda: (v.destroy(), False)[1])

    def bg_view_ext(self, view):
        return next((e for e in self.exts.values() if e.bg is view), None)

    # ---- JS calls into contexts ---------------------------------------------------------------------
    def js(self, view, body, world=None, done=None):
        """Run an async function body in a view; done(result_python_or_None, error_or_None)."""
        def fin(v, res, *_):
            try:
                val = v.call_async_javascript_function_finish(res)
                out = None if val is None or val.is_undefined() or val.is_null() else json.loads(val.to_json(0) or "null")
                done and done(out, None)
            except Exception as ex:
                done and done(None, ex)
        try:
            view.call_async_javascript_function(body, -1, None, world, None, None, fin)
        except Exception as ex:
            done and done(None, ex)

    def ext_pages(self, e):
        """Open extension pages (popup, options tabs) besides the background."""
        out = [p for p in getattr(self, "popups", []) if getattr(p, "ext_id", None) == e.id]
        if getattr(e, "offscreen", None) is not None:
            out.append(e.offscreen)
        out += getattr(e, "devtools", [])
        for t in self.app.all_tabs():
            if (t.view.get_uri() or "").startswith(f"chrome-extension://{e.id}/"):
                out.append(t.view)
        return out

    def emit_ext(self, e, path, args, bg_only=False, content=False):
        body = f"if (globalThis.__qsext) __qsext.emit({json.dumps(path)}, {json.dumps(args)});"
        targets = [e.bg] if e.bg is not None else []
        if not bg_only:
            targets += self.ext_pages(e)
        for v in targets:
            if v is e.bg and not getattr(e, "bg_ready", False):
                e.bg_queue.append(lambda v=v: self.js(v, body))
            else:
                self.js(v, body)
        if content:
            for t in self.app.all_tabs():
                if e.id in getattr(t, "ext_items", {}):
                    self.js(t.view, body, e.world)

    def emit_all(self, path, args):
        for e in self.enabled():
            self.emit_ext(e, path, args)

    # ---- tab helpers --------------------------------------------------------------------------------
    def tab_info(self, t):
        win = t.win
        return {"id": id(t), "index": win.tabs.index(t) if t in win.tabs else 0, "windowId": id(win), "active": win.current is t,
                "highlighted": win.current is t, "selected": win.current is t, "pinned": bool(getattr(t, "pinned", False)), "incognito": bool(win.private),
                "url": t.view.get_uri() or getattr(t, "uri", "") or "", "title": t.view.get_title() or t.title.get_text(),
                "status": "loading" if t.view.is_loading() else "complete", "audible": bool(t.view.is_playing_audio()),
                "mutedInfo": {"muted": bool(t.view.get_is_muted())}, "discarded": bool(getattr(t, "discarded", False)),
                "favIconUrl": None, "width": t.view.get_allocated_width(), "height": t.view.get_allocated_height()}

    def tab_of_view(self, view):
        return next((t for t in self.app.all_tabs() if t.view is view), None)

    def current_tab(self):
        w = self.app.get_active_window()
        w = w if hasattr(w, "current") else next((x for x in self.app.get_windows() if hasattr(x, "current")), None)
        return w.current if w else None

    # ---- tab events from the browser ----------------------------------------------------------------
    def tab_event(self, kind, tab, extra=None):
        if not self.exts or getattr(tab.win, "private", False):
            return
        try:
            info = self.tab_info(tab)
        except Exception:
            return
        if kind == "updated":
            self.emit_all("tabs.onUpdated", [info["id"], extra or {}, info])
            if (extra or {}).get("status"):
                d = {"tabId": info["id"], "url": info["url"], "frameId": 0, "parentFrameId": -1, "processId": 1, "timeStamp": time.time() * 1000,
                     "documentLifecycle": "active", "frameType": "outermost_frame"}
                if extra["status"] == "loading":
                    for e in self.exts.values(): e.tab_popup.pop(info["id"], None)   # a tab's own popup lasts until it goes to another page
                    self.emit_all("webNavigation.onBeforeNavigate", [d])
                    self.emit_all("webNavigation.onCommitted", [{**d, "transitionType": "link", "transitionQualifiers": []}])
                else:
                    self.emit_all("webNavigation.onDOMContentLoaded", [d])
                    self.emit_all("webNavigation.onCompleted", [d])
        elif kind == "activated":
            self.emit_all("tabs.onActivated", [{"tabId": info["id"], "windowId": info["windowId"]}])
        elif kind == "created":
            self.emit_all("tabs.onCreated", [info])
        elif kind == "removed":
            for e in self.exts.values(): e.tab_popup.pop(info["id"], None)
            self.emit_all("tabs.onRemoved", [info["id"], {"windowId": info["windowId"], "isWindowClosing": False}])
        if kind in ("activated", "updated"):
            self.refresh_toolbars()

    # ---- the API ------------------------------------------------------------------------------------
    def _resolve(self, view, msg, tab):
        tok = msg.get("t") or ""
        if tok:
            e = next((x for x in self.exts.values() if x.token == tok), None)
            return (e, "content") if e and tab is not None else (None, None)
        e = self.exts.get(getattr(view, "ext_id", None))
        if e is None:
            uri = view.get_uri() or ""
            if uri.startswith("chrome-extension://"):
                e = self.exts.get(urllib.parse.urlsplit(uri).netloc)
        if e is None:
            return None, None
        return e, ("background" if e.bg is view else "page")

    def message(self, view, value, reply, tab):
        try:
            msg = json.loads(value.to_json(0))
            e, ctx = self._resolve(view, msg, tab)
            if e is None or not e.meta.get("enabled", True):
                reply.return_error_message("Not allowed"); return
            sender = {"id": e.id, "url": view.get_uri() or ""}
            if tab is not None:
                sender["tab"] = self.tab_info(tab); sender["frameId"] = 0
            sender["origin"] = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(sender["url"]))

            def ok(r):
                reply.return_value(JavaScriptCore.Value.new_from_json(value.get_context(), json.dumps(r)))

            def fail(err):
                reply.return_error_message(str(err))
            self.api(e, ctx, view, tab, sender, msg.get("m"), msg.get("a") or [], ok, fail)
        except Exception as ex:
            reply.return_error_message(str(ex))

    def _storage(self, e):
        return self.app.store.kv_get("extstore:" + e.id) or {}

    def api(self, e, ctx, view, tab, sender, m, a, ok, fail):
        A = lambda i, d=None: a[i] if len(a) > i and a[i] is not None else d
        if m == "storage.get":
            area, keys = A(0, "local"), A(1)
            data = (self._session(e) if area == "session" else self._storage(e).get(area if area != "sync" else "local", {}))
            if keys is None:
                ok(data)
            elif isinstance(keys, str):
                ok({keys: data[keys]} if keys in data else {})
            elif isinstance(keys, list):
                ok({k: data[k] for k in keys if k in data})
            elif isinstance(keys, dict):
                ok({k: data.get(k, d) for k, d in keys.items()})
            else:
                ok({})
        elif m in ("storage.set", "storage.remove", "storage.clear"):
            area = A(0, "local")
            name = "local" if area == "sync" else area
            if area == "session":
                data = self._session(e)
            else:
                allst = self._storage(e); data = allst.setdefault(name, {})
            changes = {}
            if m == "storage.set":
                for k, v in (A(1, {}) or {}).items():
                    changes[k] = {"oldValue": data.get(k), "newValue": v} if k in data else {"newValue": v}
                    data[k] = v
            else:
                keys = list(data) if m == "storage.clear" else ([A(1)] if isinstance(A(1), str) else list(A(1, [])))
                for k in keys:
                    if k in data:
                        changes[k] = {"oldValue": data.pop(k)}
            if area != "session":
                self.app.store.kv_set("extstore:" + e.id, allst)
            ok(None)
            if changes:
                self.emit_ext(e, "storage.onChanged", [changes, area], content=True)
        elif m == "runtime.sendMessage":
            self.send_to_extension(e, A(0), sender, view, ok, fail)
        elif m == "tabs.sendMessage":
            t = self.app.tab_by_id(A(0))
            if not t:
                return fail("No tab with id: %s" % A(0))
            body = f"return await __qsext.dispatch({json.dumps(A(1))}, {json.dumps(sender)});"
            self.js(t.view, f"if (!globalThis.__qsext) throw new Error('Could not establish connection. Receiving end does not exist.'); {body}", e.world,
                    lambda r, err: fail("Could not establish connection. Receiving end does not exist.") if err or not r or r.get("none") else ok(r.get("v")))
        elif m == "port.open":
            self.port_open(e, ctx, view, tab, sender, A(0), A(1, ""), A(2), ok, fail)
        elif m == "port.post":
            self.port_post(view, tab, e, A(0), A(1)); ok(None)
        elif m == "port.close":
            self.port_close(view, tab, e, A(0)); ok(None)
        elif m == "runtime.openOptionsPage":
            p = self.options_page(e)
            if p:
                self.app.get_active_window().open_tab(f"chrome-extension://{e.id}/{p}")
            ok(None)
        elif m == "runtime.reload":
            self.stop_background(e); self.start_background(e); ok(None)
        elif m == "tabs.query":
            ok(self.tabs_query(A(0, {}), view))
        elif m == "tabs.get":
            t = self.app.tab_by_id(A(0))
            ok(self.tab_info(t)) if t else fail("No tab with id: %s" % A(0))
        elif m == "tabs.getCurrent":
            t = tab or self.tab_of_view(view)
            ok(self.tab_info(t) if t and ctx != "content" else None)
        elif m == "tabs.create":
            p = A(0, {})
            w = self.app.get_active_window()
            w = w if hasattr(w, "open_tab") else self.app.new_window()
            url = self._abs(e, p.get("url") or "quicksilver://app/home/index.html")
            t = w.open_tab(url, select=p.get("active", True) is not False)
            ok(self.tab_info(t))
        elif m == "tabs.update":
            t = self.app.tab_by_id(A(0)) or self.current_tab()
            p = A(1, {})
            if not t:
                return fail("No tab")
            if p.get("url"):
                t.load(self._abs(e, p["url"]))
            if p.get("active") or p.get("highlighted"):
                t.win.select_tab(t); t.win.present()
            if "muted" in p:
                t.view.set_is_muted(bool(p["muted"]))
            if "pinned" in p and hasattr(t, "set_pinned"):
                t.set_pinned(bool(p["pinned"]))
            ok(self.tab_info(t))
        elif m == "tabs.remove":
            ids = A(0); ids = ids if isinstance(ids, list) else [ids]
            for i in ids:
                t = self.app.tab_by_id(i)
                if t:
                    t.win.close_tab(t)
            ok(None)
        elif m == "tabs.reload":
            t = self.app.tab_by_id(A(0)) or self.current_tab()
            if t:
                (t.view.reload_bypass_cache if (A(1, {}) or {}).get("bypassCache") else t.view.reload)()
            ok(None)
        elif m == "tabs.duplicate":
            t = self.app.tab_by_id(A(0))
            ok(self.tab_info(t.win.open_tab(t.view.get_uri(), after=t)) if t else None)
        elif m in ("tabs.executeScript", "tabs.insertCSS"):
            t = self.app.tab_by_id(A(0)) or self.current_tab()
            d = A(1, {}) or {}
            if not t:
                return fail("No tab")
            if m == "tabs.insertCSS":
                css = d.get("code") or (open(e.file(d["file"]), encoding="utf-8").read() if d.get("file") and e.file(d["file"]) else "")
                return self.insert_css(t, e, css, lambda: ok(None))
            code = d.get("code") or (open(e.file(d["file"]), encoding="utf-8").read() if d.get("file") and e.file(d["file"]) else "")
            self.exec_in_tab(t, e, f"return [ (0, eval)({json.dumps(code)}) ];", lambda r, err: fail(err) if err else ok(r))
        elif m == "scripting.executeScript":
            d = A(0, {})
            t = self.app.tab_by_id((d.get("target") or {}).get("tabId"))
            if not t:
                return fail("No tab with id: %s" % (d.get("target") or {}).get("tabId"))
            if d.get("func"):
                body = f"return [{{frameId: 0, result: await ({d['func']})(...{json.dumps(d.get('args') or [])})}}];"
            else:
                code = "\n;\n".join(open(e.file(f), encoding="utf-8").read() for f in d.get("files") or [] if e.file(f))
                body = f"return [{{frameId: 0, result: (0, eval)({json.dumps(code)})}}];"
            world = None if d.get("world") == "MAIN" else e.world
            self.exec_in_tab(t, e, body, lambda r, err: fail(err) if err else ok(r), world=world)
        elif m == "scripting.insertCSS":
            d = A(0, {})
            t = self.app.tab_by_id((d.get("target") or {}).get("tabId"))
            if not t:
                return fail("No tab")
            css = d.get("css") or "\n".join(open(e.file(f), encoding="utf-8").read() for f in d.get("files") or [] if e.file(f))
            self.insert_css(t, e, css, lambda: ok(None))
        elif m == "tabs.captureVisibleTab":
            t = self.current_tab()
            if not t:
                return fail("No tab")
            self.capture(t, ok, fail)
        elif m in ("windows.getCurrent", "windows.get", "windows.getAll"):
            wins = [w for w in self.app.get_windows() if hasattr(w, "tabs")]
            info = lambda w, full: {"id": id(w), "focused": w.is_active(), "incognito": bool(w.private), "type": "normal", "state": "maximized" if w.is_maximized() else "normal",
                                    "alwaysOnTop": False, "top": 0, "left": 0, "width": w.get_allocated_width(), "height": w.get_allocated_height(),
                                    **({"tabs": [self.tab_info(t) for t in w.tabs]} if full else {})}
            populate = any(isinstance(x, dict) and x.get("populate") for x in a)
            if m == "windows.getAll":
                ok([info(w, populate) for w in wins])
            else:
                w = (tab.win if tab else None) or self.app.get_active_window()
                w = w if hasattr(w, "tabs") else (wins[0] if wins else None)
                ok(info(w, populate) if w else None)
        elif m == "windows.create":
            p = A(0, {}) or {}
            urls = p.get("url") or []
            urls = [urls] if isinstance(urls, str) else urls
            w = self.app.new_window(private=bool(p.get("incognito")), url=self._abs(e, urls[0]) if urls else None)
            for u in urls[1:]:
                w.open_tab(self._abs(e, u), select=False)
            ok({"id": id(w), "focused": True, "tabs": [self.tab_info(t) for t in w.tabs]})
        elif m == "windows.remove":
            w = next((x for x in self.app.get_windows() if id(x) == A(0)), None)
            if w:
                w.close()
            ok(None)
        elif m == "fonts.list":
            ok([{"fontId": n, "displayName": n} for n in sorted({f.get_name() for f in self.app.get_active_window().get_pango_context().list_families()})])
        elif m.startswith("action."):
            self.action_api(e, m[7:], a, ok)
        elif m == "notifications.create":
            nid, o = A(0) or secrets.token_hex(4), A(1, {})
            notify(self.app, o.get("title") or e.name, o.get("message") or "")
            ok(nid)
        elif m == "offscreen.createDocument":
            if getattr(e, "offscreen", None) is not None:
                return fail("Only a single offscreen document may be created.")
            v = e.offscreen = self.ext_view(e, related=self.bg_root)
            st = {"done": False}

            def loaded(view, ev):
                if ev == WebKit2.LoadEvent.FINISHED and not st["done"]:
                    st["done"] = True; ok(None)
            v.connect("load-changed", loaded)
            v.load_uri(self._abs(e, (A(0, {}) or {}).get("url") or ""))
        elif m == "offscreen.hasDocument":
            ok(getattr(e, "offscreen", None) is not None)
        elif m == "offscreen.closeDocument":
            v = getattr(e, "offscreen", None)
            if v is None:
                return fail("No current offscreen document.")
            e.offscreen = None; v.destroy(); ok(None)
        elif m == "runtime.getContexts":
            f = A(0, {}) or {}
            out = []
            if e.bg is not None:
                out.append({"contextType": "BACKGROUND", "documentUrl": e.bg.get_uri(), "tabId": -1, "windowId": -1, "frameId": -1, "incognito": False})
            if getattr(e, "offscreen", None) is not None:
                out.append({"contextType": "OFFSCREEN_DOCUMENT", "documentUrl": e.offscreen.get_uri(), "tabId": -1, "windowId": -1, "frameId": -1, "incognito": False})
            for p in getattr(self, "popups", []):
                if getattr(p, "ext_id", None) == e.id:
                    out.append({"contextType": "POPUP", "documentUrl": p.get_uri(), "tabId": -1, "windowId": -1, "frameId": 0, "incognito": False})
            for t in self.app.all_tabs():
                if (t.view.get_uri() or "").startswith(f"chrome-extension://{e.id}/"):
                    out.append({"contextType": "TAB", "documentUrl": t.view.get_uri(), "tabId": id(t), "windowId": id(t.win), "frameId": 0, "incognito": False})
            for c in out:
                c["contextId"] = c["documentId"] = hashlib.sha1((c["contextType"] + c["documentUrl"]).encode()).hexdigest()
                c["documentOrigin"] = f"chrome-extension://{e.id}"
            keep = lambda c: (not f.get("contextTypes") or c["contextType"] in f["contextTypes"]) and \
                (not f.get("documentUrls") or c["documentUrl"] in f["documentUrls"]) and (not f.get("tabIds") or c["tabId"] in f["tabIds"])
            ok([c for c in out if keep(c)])
        elif m in ("webNavigation.getFrame", "webNavigation.getAllFrames"):
            q = A(0, {}) or {}
            t = self.app.tab_by_id(q.get("tabId"))
            if not t:
                return ok(None if m.endswith("getFrame") else [])
            fr = {"url": t.view.get_uri() or "", "frameId": 0, "parentFrameId": -1, "errorOccurred": False, "processId": 1,
                  "documentLifecycle": "active", "frameType": "outermost_frame"}
            ok((fr if q.get("frameId", 0) == 0 else None) if m.endswith("getFrame") else [fr])
        elif m.startswith("sidePanel."):
            op, o = m[10:], A(0, {}) or {}
            sp = e.meta.setdefault("side_panel", {"path": (e.manifest.get("side_panel") or {}).get("default_path"), "enabled": True, "openPanelOnActionClick": False})
            if op == "setOptions":
                sp.update({k: o[k] for k in ("path", "enabled") if k in o}); self._save(); ok(None)
            elif op == "getOptions":
                ok({"path": sp.get("path"), "enabled": sp.get("enabled", True)})
            elif op == "setPanelBehavior":
                sp["openPanelOnActionClick"] = bool(o.get("openPanelOnActionClick")); self._save(); ok(None)
            elif op == "getPanelBehavior":
                ok({"openPanelOnActionClick": sp.get("openPanelOnActionClick", False)})
            elif op == "open":
                if not sp.get("path") or not sp.get("enabled", True):
                    return fail("No active side panel for this extension.")
                self.app.new_window(url=self._abs(e, sp["path"])); ok(None)
            else:
                fail(f"sidePanel.{op} is not supported in Quicksilver yet")
        elif m.startswith("dnr."):
            self.dnr_api(e, m[4:], a, ok, fail)
        elif m == "net.fetch" and ctx != "content":
            self.net_fetch(e, A(0, ""), A(1, "GET"), A(2, []), A(3), ok, fail)
        elif m.startswith("cookies."):
            self.cookies_api(e, m[8:], A(0, {}) or {}, ok, fail)
        elif m == "contentScripts.register":
            ok(self.page_script(e, A(0, {})))
        elif m == "contentScripts.unregister":
            self.drop_page_script(e, A(0)); ok(None)
        elif m == "devtools.eval":
            t = self.app.tab_by_id(getattr(view, "devtools_tab", None))
            if not t:
                return fail("The inspected tab is gone.")
            self.exec_in_tab(t, e, f"try {{ return {{v: (0, eval)({json.dumps(A(0, ''))})}}; }} catch (x) {{ return {{x: String(x)}}; }}",
                             lambda r, err: fail(err) if err else ok(r or {}), world=None)
        elif m == "permissions.contains":
            ok(e.has_permissions(A(0, {})))
        elif m == "permissions.request":
            self.request_permissions(e, A(0, {}), ok, fail)
        elif m == "permissions.remove":
            g, w = e.meta.get("granted") or {}, A(0, {})
            left = {k: [x for x in g.get(k) or [] if x not in (w.get(k) or [])] for k in ("permissions", "origins")}
            gone = left != {k: g.get(k) or [] for k in left}
            e.meta["granted"] = left; self._save(); self.apply_hosts(e); ok(gone)
            if gone:
                self.emit_ext(e, "permissions.onRemoved", [w])
        elif m == "permissions.getAll":
            have = e.permissions()
            ok({"permissions": sorted({x for x in have if x != "<all_urls>" and "://" not in x}), "origins": sorted({x for x in have if x == "<all_urls>" or "://" in x})})
        elif m.startswith("privacy."):
            self.privacy_api(e, m[8:], A(0), A(1), ok)
        elif m == "scripting.registerContentScripts":
            have = {x["id"] for x in self.registered_scripts(e)}
            new = A(0, [])
            for x in new:
                if not x.get("id") or x["id"].startswith("_") or x["id"] in have:
                    return fail(f"Duplicate script ID '{x.get('id')}'" if x.get("id") in have else "Invalid script ID")
                if not x.get("matches"):
                    return fail(f"Script with ID '{x['id']}' must specify 'matches'.")
                have.add(x["id"])
            self.set_registered_scripts(e, self.registered_scripts(e) + new); ok(None)
        elif m == "scripting.updateContentScripts":
            upd = {x.get("id"): x for x in A(0, [])}
            cur = self.registered_scripts(e)
            missing = [i for i in upd if i not in {x["id"] for x in cur}]
            if missing:
                return fail(f"Script with ID '{missing[0]}' does not exist.")
            self.set_registered_scripts(e, [{**x, **upd.get(x["id"], {})} for x in cur]); ok(None)
        elif m == "scripting.unregisterContentScripts":
            ids = (A(0, {}) or {}).get("ids")
            self.set_registered_scripts(e, [x for x in self.registered_scripts(e) if ids is not None and x["id"] not in ids]); ok(None)
        elif m == "scripting.getRegisteredContentScripts":
            ids = (A(0, {}) or {}).get("ids")
            ok([x for x in self.registered_scripts(e) if ids is None or x["id"] in ids])
        elif m == "downloads.download":
            o = A(0, {})
            w = self.app.get_active_window()
            if hasattr(w, "current") and o.get("url"):
                w.current.view.download_uri(o["url"])
            ok(int(time.time() * 1000) % 2 ** 31)
        else:
            fail(f"{m} is not supported in Quicksilver yet")

    def _abs(self, e, url):
        if re.match(r"^[a-z][a-z0-9+.-]*:", url or ""):
            return url
        return f"chrome-extension://{e.id}/{(url or '').lstrip('/')}"

    def _session(self, e):
        if not hasattr(e, "session_store"):
            e.session_store = {}
        return e.session_store

    def tabs_query(self, q, view):
        out = []
        cur_win = self.app.get_active_window()
        for t in self.app.all_tabs():
            if t.win.private:
                continue
            i = self.tab_info(t)
            if q.get("active") is not None and i["active"] != q["active"]:
                continue
            if (q.get("currentWindow") or q.get("lastFocusedWindow")) and t.win is not cur_win:
                continue
            if q.get("windowId") not in (None, -2) and i["windowId"] != q["windowId"]:
                continue
            if q.get("pinned") is not None and i["pinned"] != q["pinned"]:
                continue
            if q.get("audible") is not None and i["audible"] != q["audible"]:
                continue
            if q.get("status") and i["status"] != q["status"]:
                continue
            if q.get("title") and not re.match("^" + re.escape(q["title"]).replace(r"\*", ".*") + "$", i["title"] or ""):
                continue
            pats = q.get("url")
            if pats:
                pats = [pats] if isinstance(pats, str) else pats
                if not any(match_url(p, i["url"]) for p in pats):
                    continue
            out.append(i)
        return out

    def exec_in_tab(self, t, e, body, done, world="__ext__"):
        world = e.world if world == "__ext__" else world
        if world != e.world:
            return self.js(t.view, body, world, done)

        def ready(has, err):
            if has or err:
                return self.js(t.view, body, world, done)
            # no manifest content script matched this page, so the extension's world has no chrome.* yet
            self.js(t.view, e.shim("content", e.token), world, lambda r, err: self.js(t.view, body, world, done))
        self.js(t.view, "return !!globalThis.__qsext;", world, ready)

    def insert_css(self, t, e, css, done):
        body = f"const s = document.createElement('style'); s.textContent = {json.dumps(css)}; (document.head || document.documentElement).append(s);"
        self.js(t.view, body, e.world, lambda r, err: done())

    def capture(self, t, ok, fail):
        def got(v, res, *_):
            try:
                surf = v.get_snapshot_finish(res)
                import cairo
                buf = io.BytesIO()
                surf.write_to_png(buf)
                import base64
                ok("data:image/png;base64," + base64.b64encode(buf.getvalue()).decode())
            except Exception as ex:
                fail(ex)
        t.view.get_snapshot(WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE, None, got)

    # ---- messaging between contexts -----------------------------------------------------------------
    def send_to_extension(self, e, msg, sender, from_view, ok, fail):
        targets = []
        if e.bg is not None and e.bg is not from_view:
            targets.append(e.bg)
        targets += [v for v in self.ext_pages(e) if v is not from_view]
        body = f"return await __qsext.dispatch({json.dumps(msg)}, {json.dumps(sender)});"

        def step(i):
            if i >= len(targets):
                return fail("Could not establish connection. Receiving end does not exist.")
            v = targets[i]
            run = lambda: self.js(v, "if (!globalThis.__qsext) return {none: true}; " + body, None,
                                  lambda r, err: step(i + 1) if err or not r or r.get("none") else ok(r.get("v")))
            if v is e.bg and not getattr(e, "bg_ready", False):
                e.bg_queue.append(run)
            else:
                run()
        step(0)

    def _endpoint(self, view, tab, e):
        return (view, e.world if tab is not None and (view.get_uri() or "").split(":")[0] != "chrome-extension" else None)

    def port_open(self, e, ctx, view, tab, sender, pid, name, to_tab, ok, fail):
        me = (view, e.world if ctx == "content" else None)
        if to_tab is not None:
            t = self.app.tab_by_id(to_tab)
            targets = [(t.view, e.world)] if t else []
        else:
            targets = ([(e.bg, None)] if e.bg is not None and e.bg is not view else []) + [(v, None) for v in self.ext_pages(e) if v is not view]
        body = f"return globalThis.__qsext ? __qsext.portOpen({json.dumps(pid)}, {json.dumps(name)}, {json.dumps(sender)}) : false;"

        def step(i):
            if i >= len(targets):
                return fail("Could not establish connection. Receiving end does not exist.")
            v, world = targets[i]
            run = lambda: self.js(v, body, world, lambda r, err: (self.ports.__setitem__(pid, {"a": me, "b": (v, world)}), ok(None)) if r and not err else step(i + 1))
            if v is e.bg and not getattr(e, "bg_ready", False):
                e.bg_queue.append(run)
            else:
                run()
        step(0)

    def _other(self, pid, view):
        p = self.ports.get(pid)
        if not p:
            return None
        return p["b"] if p["a"][0] is view else p["a"]

    def port_post(self, view, tab, e, pid, msg):
        o = self._other(pid, view)
        if o:
            self.js(o[0], f"if (globalThis.__qsext) __qsext.portMessage({json.dumps(pid)}, {json.dumps(msg)});", o[1])

    def port_close(self, view, tab, e, pid):
        o = self._other(pid, view)
        self.ports.pop(pid, None)
        if o:
            self.js(o[0], f"if (globalThis.__qsext) __qsext.portClosed({json.dumps(pid)});", o[1])

    def view_gone(self, view):
        for pid, p in list(self.ports.items()):
            if p["a"][0] is view or p["b"][0] is view:
                other = p["b"] if p["a"][0] is view else p["a"]
                self.ports.pop(pid, None)
                self.js(other[0], f"if (globalThis.__qsext) __qsext.portClosed({json.dumps(pid)});", other[1])

    # ---- store pages --------------------------------------------------------------------------------
    def _store_msg(self, tab, value, reply):
        try:
            msg = json.loads(value.to_json(0))
            uri = tab.view.get_uri() or ""
            kind, key = self.store_for(uri)
            if not kind:
                reply.return_error_message("Not an extension page"); return
            installed = key in self.exts or any(e.meta.get("source", "").split("?")[0].rstrip("/") == uri.split("?")[0].rstrip("/") for e in self.exts.values())
            res = lambda d: reply.return_value(JavaScriptCore.Value.new_from_json(value.get_context(), json.dumps(d)))
            if "check" in msg:
                return res({"installed": installed})
            self.install_from_url(uri, parent=tab.win, done=lambda e, err: reply.return_error_message(str(err)) if err else res({"installed": e is not None}))
        except Exception as ex:
            reply.return_error_message(str(ex))

    # ---- toolbar ------------------------------------------------------------------------------------
    def toolbar(self, win):
        box = Gtk.Box(spacing=2)
        box.get_style_context().add_class("ext-bar")
        self.toolbars.append((win, box))
        win.connect("destroy", lambda *_: self.toolbars.remove((win, box)) if (win, box) in self.toolbars else None)
        self._fill(win, box)
        return box

    def refresh_toolbars(self):
        for win, box in list(self.toolbars):
            self._fill(win, box)

    def _fill(self, win, box):
        if not hasattr(self, "_manage"):
            self._manage = {}
        keep = self._manage.get(box)   # rebuilt only when closed, so a page update can't shut the open panel
        for c in box.get_children():
            if c is not keep:
                box.remove(c)
        if win.private:
            return
        if keep is None:
            keep = self._manage[box] = self._manage_button(win)
            box.pack_start(keep, False, False, 0)
            box.connect("destroy", lambda *_: self._manage.pop(box, None))
        elif not keep.get_active():
            keep.refill()
        cur = getattr(win, "current", None)
        tid = id(cur) if cur else None
        for e in self.enabled():
            if not e.has_action():
                continue
            b = Gtk.Button()
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.set_focus_on_click(False)
            b.get_style_context().add_class("ext-btn")
            ov = Gtk.Overlay()
            img = Gtk.Image()
            f = e.icon_file(32)
            if f:
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_size(f, 32, 32)
                    scale = win.get_scale_factor()
                    surf = Gdk.cairo_surface_create_from_pixbuf(pb, 2, win.get_window()) if win.get_window() else None
                    if surf:
                        img.set_from_surface(surf)
                    else:
                        img.set_from_pixbuf(pb.scale_simple(16, 16, GdkPixbuf.InterpType.BILINEAR))
                except Exception:
                    img.set_from_icon_name("application-x-addon-symbolic", Gtk.IconSize.MENU)
            else:
                img.set_from_icon_name("application-x-addon-symbolic", Gtk.IconSize.MENU)
            ov.add(img)
            text = e.badge.get(tid, e.badge.get(None, ""))
            if text:
                lbl = Gtk.Label(label=text[:4])
                lbl.get_style_context().add_class("ext-badge")
                lbl.set_halign(Gtk.Align.END); lbl.set_valign(Gtk.Align.END)
                css = Gtk.CssProvider()
                css.load_from_data(f"label {{ background: {e.badge_color}; }}".encode())
                lbl.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
                ov.add_overlay(lbl)
            b.add(ov)
            b.set_tooltip_text(e.title or e.action().get("default_title") or e.name)
            b.connect("clicked", lambda btn, e=e: self.action_clicked(win, btn, e))
            box.pack_start(b, False, False, 0)
        box.reorder_child(keep, -1)
        box.show_all()

    def _manage_button(self, win):
        """The puzzle-piece button: every extension with an on/off switch, and ways to add more."""
        b = Gtk.MenuButton()
        b.set_relief(Gtk.ReliefStyle.NONE); b.set_focus_on_click(False); b.get_style_context().add_class("ext-btn")
        b.set_image(Gtk.Image.new_from_icon_name("application-x-addon-symbolic", Gtk.IconSize.MENU))
        b.set_tooltip_text("Extensions (Ctrl+Shift+E)")
        pop = Gtk.Popover(); b.set_popover(pop)

        def fill(*_):
            for c in pop.get_children():
                pop.remove(c)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=8); col.set_size_request(280, -1)
            head = Gtk.Label(label="Extensions", xalign=0); head.get_style_context().add_class("dim-label"); col.pack_start(head, False, False, 4)
            exts = sorted(self.exts.values(), key=lambda e: e.name.lower())
            if not exts:
                col.pack_start(Gtk.Label(label="None yet.", xalign=0), False, False, 2)
            for e in exts:
                row = Gtk.Box(spacing=8)
                img = Gtk.Image()
                f = e.icon_file(32)
                try: img.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(f, 16, 16)) if f else img.set_from_icon_name("application-x-addon-symbolic", Gtk.IconSize.MENU)
                except Exception: img.set_from_icon_name("application-x-addon-symbolic", Gtk.IconSize.MENU)
                name = Gtk.Label(label=e.name, xalign=0); name.set_ellipsize(3); name.set_hexpand(True)
                sw = Gtk.Switch(active=e.meta.get("enabled", True), valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda s, _p, eid=e.id: self.set_enabled(eid, s.get_active()))
                row.pack_start(img, False, False, 0); row.pack_start(name, True, True, 0); row.pack_start(sw, False, False, 0)
                col.pack_start(row, False, False, 2)
            col.pack_start(Gtk.Separator(), False, False, 4)

            def item(label, fn):
                m = Gtk.ModelButton(text=label)
                m.connect("clicked", lambda *_: (pop.popdown(), fn()))
                col.pack_start(m, False, False, 0)
            for e in exts:
                if e.manifest.get("devtools_page") and e.meta.get("enabled", True):
                    item(f"{e.name} panels for this page", lambda e=e: self.open_devtools(win, e))
            item("Load unpacked extension…", lambda: self._pick(win, True))
            item("Add from file (.crx, .xpi, .zip)…", lambda: self._pick(win, False))
            item("Get extensions from the Chrome Web Store", lambda: win.open_tab("https://chromewebstore.google.com/"))
            item("Manage extensions", lambda: win.open_tab("quicksilver://app/extensions/extensions.html"))
            col.show_all(); pop.add(col)
        fill()
        pop.connect("closed", fill)
        b.refill = fill
        return b

    def _pick(self, win, folder):
        if folder:
            d = Gtk.FileChooserNative.new("Load unpacked extension", win, Gtk.FileChooserAction.SELECT_FOLDER, "Load", "Cancel")
        else:
            d = Gtk.FileChooserNative.new("Add extension from file", win, Gtk.FileChooserAction.OPEN, "Add", "Cancel")
            f = Gtk.FileFilter(); f.set_name("Extensions (.crx, .xpi, .zip)")
            for pat in ("*.crx", "*.xpi", "*.zip"):
                f.add_pattern(pat)
            d.add_filter(f)
        if d.run() == Gtk.ResponseType.ACCEPT:
            self.install_from_url(d.get_filename(), parent=win, done=lambda e, err: err and self._error(win, err))

    @staticmethod
    def _error(win, err):
        m = Gtk.MessageDialog(transient_for=win, modal=True, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text="The extension couldn't be added")
        m.format_secondary_text(str(err)); m.run(); m.destroy()

    @staticmethod
    def popup_path(win, e):
        return e.tab_popup.get(id(win.current), e.popup) if win.current else e.popup

    def action_clicked(self, win, btn, e):
        if e.file(self.popup_path(win, e)):
            self.open_popup(win, btn, e)
        else:
            t = win.current
            self.emit_ext(e, "action.onClicked", [self.tab_info(t)] if t else [], bg_only=True)
            self.emit_ext(e, "browserAction.onClicked", [self.tab_info(t)] if t else [], bg_only=True)

    def open_devtools(self, win, e, tab=None):
        """The extension's devtools_page in its own window, looking at one tab; ext/api.js shows its panels as tabs."""
        tab = tab or win.current
        if tab is None or not e.file(e.manifest.get("devtools_page") or ""):
            return
        v = self.ext_view(e)
        v.devtools_tab = id(tab)
        e.devtools = getattr(e, "devtools", []) + [v]
        w = Gtk.Window(title=f"{e.name} — {tab.view.get_title() or tab.view.get_uri() or ''}", application=self.app)
        w.set_default_size(960, 640); w.add(v); w.devtools_view = v
        gone = tab.view.connect("destroy", lambda *_: w.destroy())

        def closed(*_):
            e.devtools = [x for x in e.devtools if x is not v]
            self.view_gone(v)
            if tab.view.handler_is_connected(gone):
                tab.view.disconnect(gone)
        w.connect("destroy", closed)
        v.load_uri(self._abs(e, e.manifest["devtools_page"]))
        w.show_all()
        return w

    def open_popup(self, win, btn, e):
        if not hasattr(self, "popups"):
            self.popups = []
        v = self.ext_view(e)
        self.popups.append(v)
        bar = btn.get_parent()   # the button itself is remade on every badge or icon change, which would take the popup with it
        pop = Gtk.Popover.new(bar)
        r = Gdk.Rectangle()
        r.x, r.y = btn.translate_coordinates(bar, 0, 0) or (0, 0)
        r.width, r.height = btn.get_allocated_width(), btn.get_allocated_height()
        pop.set_pointing_to(r)
        pop.get_style_context().add_class("ext-popup")
        hold = PopupBox(); hold.fix(800, 600)   # lay out at Chrome's max popup size, then shrink to the content
        hold.pack_start(v, True, True, 0); pop.add(hold)
        measure_w = ("await new Promise(r => setTimeout(r, 30)); const d = document.documentElement, p = d.style.width; d.style.width = 'max-content';"
                     "const w = Math.ceil(d.getBoundingClientRect().width); d.style.width = p; return w;")
        measure_h = ("await new Promise(r => requestAnimationFrame(() => setTimeout(r, 30))); const d = document.documentElement, b = document.body || d;"
                     "return Math.ceil(Math.max(d.getBoundingClientRect().height, b.getBoundingClientRect().bottom + parseFloat(getComputedStyle(b).marginBottom || 0)));")
        state = {"shown": False}

        def show(w, h):
            hold.fix(w, h)
            if not state["shown"]:
                state["shown"] = True
                pop.show_all(); pop.popup(); v.grab_focus()

        # popups built by a script only take their size once it has run, so follow the page while the popup is open
        changed = ("const d = document.documentElement, b = document.body || d, n = () => [d, b].map(e => { const r = e.getBoundingClientRect(); return r.width + 'x' + r.height; }).join();"
                   "const was = n(); return await new Promise(r => { const o = new ResizeObserver(() => { if (n() !== was) { o.disconnect(); r(true); } }); o.observe(d); o.observe(b); });")

        def fit(view, ev=WebKit2.LoadEvent.FINISHED, left=30):
            if ev != WebKit2.LoadEvent.FINISHED or v not in self.popups:
                return

            def got_h(w, h):
                show(w, max(25, min(600, int(h or 200))))
                if left:
                    self.js(view, changed, None, lambda r, err: err or GLib.timeout_add(60, lambda: (fit(view, left=left - 1), False)[1]))

            def got_w(w, err):
                w = max(25, min(800, int(w or 320)))
                hold.fix(w, hold.size[1])
                self.js(view, measure_h, None, lambda h, err2: got_h(w, h))
            self.js(view, measure_w, None, got_w)

        def closed(*_):
            if v in self.popups:
                self.popups.remove(v)
            self.view_gone(v)
            GLib.idle_add(lambda: (v.destroy(), pop.destroy(), False)[2])
        v.connect("load-changed", fit)
        v.connect("close", lambda *_: pop.popdown())
        pop.connect("closed", closed)
        GLib.timeout_add(1500, lambda: (show(320, 200) if not state["shown"] else None, False)[1])  # slow popup: show anyway
        v.load_uri(f"chrome-extension://{e.id}/{self.popup_path(win, e)}")
        return pop

    def action_api(self, e, op, a, ok):
        d = a[0] if a and isinstance(a[0], dict) else {}
        tid = d.get("tabId")
        if op == "setBadgeText":
            e.badge[tid] = str(d.get("text") or "")
            self.refresh_toolbars(); ok(None)
        elif op == "getBadgeText":
            ok(e.badge.get(tid, e.badge.get(None, "")))
        elif op == "setBadgeBackgroundColor":
            c = d.get("color")
            if isinstance(c, list) and len(c) >= 3:
                c = "#%02x%02x%02x" % tuple(int(x) for x in c[:3])
            if isinstance(c, str) and re.match(r"^#[0-9a-fA-F]{3,8}$|^[a-z]+$", c):
                e.badge_color = c
            self.refresh_toolbars(); ok(None)
        elif op == "setTitle":
            e.title = d.get("title"); self.refresh_toolbars(); ok(None)
        elif op == "getTitle":
            ok(e.title or e.action().get("default_title") or e.name)
        elif op == "setIcon":
            if d.get("path"):
                e.icon_path = d["path"]; self.refresh_toolbars()
            ok(None)
        elif op == "setPopup":
            path = popup_file(e.id, d.get("popup"))
            if tid is None: e.popup = path
            else: e.tab_popup[tid] = path
            ok(None)
        elif op == "getPopup":
            path = e.tab_popup.get(tid, e.popup)
            ok(f"chrome-extension://{e.id}/{path}" if path else "")
        elif op == "openPopup":
            for win, box in self.toolbars:
                if win.is_active():
                    for b in box.get_children():
                        pass
            ok(None)
        else:
            ok(None)
