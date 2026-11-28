#include "qs.h"
#include <shellapi.h>
#include <shlobj.h>
#include <shellscalingapi.h>
#include <algorithm>
#include <cmath>

#ifndef QS_VERSION
#define QS_VERSION "0.0.0"
#endif

App app;
HWND g_msgWindow = nullptr;
void runUIQueue();
static const int SIDEBAR = 232, TOOLBAR = 52;
static int g_nextId = 1;

static const std::vector<std::pair<std::string, std::string>> ENGINES = {
    { "Google", "https://www.google.com/search?q=" }, { "Bing", "https://www.bing.com/search?q=" }, { "DuckDuckGo", "https://duckduckgo.com/?q=" },
    { "Brave Search", "https://search.brave.com/search?q=" }, { "Ecosia", "https://www.ecosia.org/search?q=" },
};

std::string versionString() { return QS_VERSION; }

static std::string urlEncode(const std::string& s)
{
    static const char* hex = "0123456789ABCDEF";
    std::string o;
    for (unsigned char c : s) {
        if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~') o += (char)c;
        else { o += '%'; o += hex[c >> 4]; o += hex[c & 15]; }
    }
    return o;
}
static bool matchRe(const std::string& s, const char* re);
std::string toUrl(const std::string& text)
{
    std::string s = text;
    s.erase(0, s.find_first_not_of(" \t\r\n"));
    s.erase(s.find_last_not_of(" \t\r\n") + 1);
    if (s.empty()) return {};
    if (matchRe(s, R"(^[a-zA-Z][\w+.-]*:.*)") && !matchRe(s, R"(^[\w-]+\.[\w-]+:\d.*)")) return s;
    if (matchRe(s, R"(^localhost(:\d+)?(/.*)?$)") || matchRe(s, R"(^[^\s/]+\.[a-zA-Z]{2,}(:\d+)?(/\S*)?$)") || matchRe(s, R"(^\d{1,3}(\.\d{1,3}){3}(:\d+)?(/.*)?$)"))
        return "https://" + s;
    std::string engine = app.prefs.value("engine", "Google");
    for (auto& e : ENGINES)
        if (e.first == engine) return e.second + urlEncode(s);
    return ENGINES[0].second + urlEncode(s);
}
#include <regex>
static bool matchRe(const std::string& s, const char* re) { return std::regex_match(s, std::regex(re)); }

// ---- prefs
static std::wstring prefsFile() { return dataDir() + L"\\prefs.json"; }
void App::savePrefs() { writeText(prefsFile(), prefs.dump()); }
static void loadPrefs()
{
    app.prefs = { { "engine", "Google" }, { "mode", "dark" }, { "accent", "#8fb39b" } };
    std::string s = readText(prefsFile());
    if (s.empty()) {
        // the Electron builds (2.x) kept theirs in %APPDATA%\Quicksilver
        PWSTR p = nullptr;
        if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_RoamingAppData, 0, nullptr, &p))) s = readText(std::wstring(p) + L"\\Quicksilver\\prefs.json");
        CoTaskMemFree(p);
    }
    json j = json::parse(s, nullptr, false);
    if (j.is_object())
        for (auto& [k, v] : j.items()) app.prefs[k] = v;
}

Win* App::focused()
{
    HWND f = GetForegroundWindow();
    for (auto* w : wins)
        if (w->hwnd == f && !w->priv) return w;
    if (last && std::find(wins.begin(), wins.end(), last) != wins.end()) return last;
    for (auto* w : wins)
        if (!w->priv) return w;
    return nullptr;
}
std::vector<Tab*> App::allTabs(bool includePrivate)
{
    std::vector<Tab*> out;
    for (auto* w : wins)
        if (includePrivate || !w->priv)
            for (auto* t : w->tabs) out.push_back(t);
    return out;
}
Tab* App::tabById(int id)
{
    for (auto* t : allTabs(true))
        if (t->id == id) return t;
    return nullptr;
}
void App::refresh() { for (auto* w : wins) w->sync(); }

std::string Tab::url() const
{
    WKURLRef u = WKPageCopyActiveURL(page);
    std::string s = S(u);
    if (u) WKRelease(u);
    return s.empty() ? pendingURL : s;
}
std::string Tab::title() const
{
    WKStringRef t = WKPageCopyTitle(page);
    std::string s = S(t);
    if (t) WKRelease(t);
    return s;
}

static Win* winOf(HWND h)
{
    HWND root = GetAncestor(h, GA_ROOT);
    for (auto* w : app.wins)
        if (w->hwnd == root) return w;
    return nullptr;
}
static Tab* tabOfPage(WKPageRef p)
{
    for (auto* w : app.wins)
        for (auto* t : w->tabs)
            if (t->page == p) return t;
    return nullptr;
}

// ---- shared WebKit setup
static WKPreferencesRef sharedPrefs(bool tor)
{
    static WKPreferencesRef normal = nullptr, torPrefs = nullptr;
    WKPreferencesRef& p = tor ? torPrefs : normal;
    if (!p) {
        p = WKPreferencesCreate();
        WKPreferencesSetDeveloperExtrasEnabled(p, !tor);
        WKPreferencesSetMediaCapabilitiesEnabled(p, false);
        if (tor) WKPreferencesSetPeerConnectionEnabled(p, false);
    }
    return p;
}

static void addBlocker(WKUserContentControllerRef ucc)
{
    if (app.blocker) WKUserContentControllerAddUserContentFilter(ucc, app.blocker);
}
static std::vector<WKUserContentControllerRef> g_uccs;

static void compileBlocker()
{
    json list = json::parse(readText(appDir() + L"\\ui\\blocklist.json"), nullptr, false);
    if (!list.is_array()) return;
    json rules = json::array();
    for (auto& h : list) {
        std::string host = h.get<std::string>(), esc;
        host = host.substr(0, host.find('/'));
        for (char c : host) { if (c == '.') esc += "\\."; else esc += c; }
        rules.push_back({ { "trigger", { { "url-filter", "^[a-z]+://([^/]+\\.)?" + esc + "[:/]" }, { "load-type", json::array({ "third-party" }) } } }, { "action", { { "type", "block" } } } });
    }
    std::wstring dir = dataDir() + L"\\rules";
    CreateDirectoryW(dir.c_str(), nullptr);
    WKStringRef path = WKS(U(dir)), id = WKS("blocklist"), src = WKS(rules.dump());
    WKUserContentExtensionStoreRef store = WKUserContentExtensionStoreCreate(path);
    WKUserContentExtensionStoreCompile(store, id, src, nullptr, [](WKUserContentFilterRef filter, WKUserContentExtensionStoreResult result, void*) {
        if (!filter) { selftestNote("blocker", "compile failed " + std::to_string((int)result)); return; }
        WKRetain(filter);
        app.blocker = filter;
        for (auto* u : g_uccs) addBlocker(u);
        selftestNote("blocker", "compiled");
    });
    WKRelease(path); WKRelease(id); WKRelease(src);
}

// ---- toolbar page <-> main
static void chromeMessage(WKScriptMessageRef msg, WKCompletionListenerRef reply, const void* ctx);

Win::Win(bool isPrivate, bool viaTor) : priv(isPrivate || viaTor), tor(viaTor)
{
    id = g_nextId++;
    bool light = app.prefs.value("mode", "dark") == "light";
    hwnd = CreateWindowExW(0, L"QuicksilverWindow", L"Quicksilver", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, 1280, 820, nullptr, nullptr, GetModuleHandleW(nullptr), this);
    SetClassLongPtrW(hwnd, GCLP_HBRBACKGROUND, (LONG_PTR)CreateSolidBrush(light ? RGB(0xe9, 0xee, 0xeb) : RGB(0x0a, 0x0e, 0x0c)));
    double s = scale();
    SetWindowPos(hwnd, nullptr, 0, 0, (int)(1280 * s), (int)(820 * s), SWP_NOMOVE | SWP_NOZORDER);

    WKWebsiteDataStoreRef store = app.store;
    if (priv) {
        store = WKWebsiteDataStoreCreateNonPersistentDataStore();
        if (tor) {
            WKURLRef proxy = WKU("socks5h://127.0.0.1:" + std::to_string(tor::port()));
            WKStringRef none = WKS("");
            WKWebsiteDataStoreEnableCustomNetworkProxySettings(store, proxy, none);
            WKRelease(proxy); WKRelease(none);
        }
    }
    pageConf = WKPageConfigurationCreate();
    WKPageConfigurationSetContext(pageConf, app.context);
    WKPageConfigurationSetWebsiteDataStore(pageConf, store);
    WKPageConfigurationSetPreferences(pageConf, sharedPrefs(tor));
    if (priv) WKRelease(store);

    WKPageConfigurationRef cc = WKPageConfigurationCreate();
    WKPageConfigurationSetContext(cc, app.context);
    WKPageConfigurationSetWebsiteDataStore(cc, app.store);
    WKPageConfigurationSetPreferences(cc, sharedPrefs(false));
    WKUserContentControllerRef ucc = WKUserContentControllerCreate();
    WKStringRef name = WKS("qs");
    WKUserContentControllerAddScriptMessageHandler(ucc, name, chromeMessage, this);
    WKRelease(name);
    WKPageConfigurationSetUserContentController(cc, ucc);
    WKRelease(ucc);
    RECT r = {};
    chrome = WKViewCreate(r, cc, hwnd);
    WKRelease(cc);
    WKViewSetIsInWindow(chrome, true);
    WKPageRef cp = WKViewGetPage(chrome);
    WKPageSetCustomBackingScaleFactor(cp, s);
    WKPageNavigationClientV0 nav = {};
    nav.base = { 0, this };
    nav.didFinishNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) { ((Win*)ci)->sync(); };
    nav.decidePolicyForNavigationAction = [](WKPageRef, WKNavigationActionRef a, WKFramePolicyListenerRef l, WKTypeRef, const void*) {
        WKURLRequestRef req = WKNavigationActionCopyRequest(a);
        WKURLRef u = WKURLRequestCopyURL(req);
        std::string url = S(u);
        WKRelease(u); WKRelease(req);
        if (url.rfind("file:", 0) == 0) WKFramePolicyListenerUse(l); else WKFramePolicyListenerIgnore(l);
    };
    WKPageSetPageNavigationClient(cp, &nav.base);
    std::string q = std::string("?") + (priv ? "private=1&" : "") + (tor ? "tor=1&" : "");
    WKURLRef cu = WKU(fileURL(appDir() + L"\\ui\\chrome.html") + q);
    WKPageLoadURL(cp, cu);
    WKRelease(cu);
    app.wins.push_back(this);
    layout();
    ShowWindow(hwnd, SW_SHOWNORMAL);
}

double Win::scale() const
{
    UINT dpi = hwnd ? GetDpiForWindow(hwnd) : GetDpiForSystem();
    return std::max(1.0, std::round(dpi / 96.0));
}
RECT Win::pageRect() const
{
    RECT c;
    GetClientRect(hwnd, &c);
    double s = scale();
    return { (LONG)(SIDEBAR * s), (LONG)(TOOLBAR * s), c.right, c.bottom };
}
void Win::layout()
{
    RECT c;
    GetClientRect(hwnd, &c);
    if (chrome) MoveWindow(WKViewGetWindow(chrome), 0, 0, c.right, c.bottom, TRUE);
    if (cur) {
        RECT p = pageRect();
        MoveWindow(cur->hwnd(), p.left, p.top, std::max<LONG>(0, p.right - p.left), std::max<LONG>(0, p.bottom - p.top), TRUE);
    }
    for (auto* t : tabs)
        if (t != cur) ShowWindow(t->hwnd(), SW_HIDE);
    if (cur) {
        ShowWindow(cur->hwnd(), SW_SHOW);
        SetWindowPos(cur->hwnd(), menus ? HWND_BOTTOM : HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
    }
}

void Win::emit(const std::string& channel, const json& data)
{
    if (!chrome) return;
    WKStringRef js = WKS("window.__qsEmit && __qsEmit(" + json(channel).dump() + ", " + data.dump() + ")");
    WKPageEvaluateJavaScriptInMainFrame(WKViewGetPage(chrome), js, nullptr, nullptr);
    WKRelease(js);
}

void Win::sync()
{
    if (!chrome) return;
    json tabsj = json::array();
    for (size_t i = 0; i < tabs.size(); i++) {
        Tab* t = tabs[i];
        std::string u = t->url(), ti = t->title();
        bool nt = u == app.newtab || u.empty();
        tabsj.push_back({ { "i", i }, { "title", nt ? "New Tab" : (ti.empty() ? u : ti) }, { "url", nt ? "" : u }, { "icon", t->favicon }, { "loading", t->loading }, { "current", t == cur } });
    }
    json engines = json::array();
    for (auto& e : ENGINES) engines.push_back(e.first);
    std::string cu = cur ? cur->url() : "";
    json st = { { "tabs", tabsj }, { "back", cur && WKPageCanGoBack(cur->page) }, { "fwd", cur && WKPageCanGoForward(cur->page) }, { "loading", cur && cur->loading },
        { "url", cu == app.newtab ? "" : cu }, { "exts", priv ? json::array() : ext::list(this) }, { "store", !priv && ext::isStorePage(cu) }, { "engine", app.prefs.value("engine", "Google") },
        { "engines", engines }, { "mode", app.prefs.value("mode", "dark") }, { "accent", app.prefs.value("accent", "#8fb39b") } };
    std::string n = ext::note();
    if (!n.empty()) st["extNote"] = n;
    if (tor) {
        std::string ts = tor::status();
        if (!ts.empty()) st["tor"] = ts;
    }
    emit("state", st);
    std::string t = cur ? cur->title() : "";
    std::wstring title = (!t.empty() && cu != app.newtab) ? W(t) + L" \u2014 Quicksilver" : L"Quicksilver";
    if (tor) title += L" (Tor)";
    else if (priv) title += L" (Private)";
    SetWindowTextW(hwnd, title.c_str());
}

// While a menu or an extension popup is open the toolbar page sits above the page view, showing a picture of the page under it.
void Win::overlay(bool on)
{
    int before = menus;
    menus = std::max(0, menus + (on ? 1 : -1));
    if ((before > 0) == (menus > 0)) return;
    if (menus && cur) {
        RECT p = pageRect();
        RECT scr = p;
        MapWindowPoints(hwnd, nullptr, (POINT*)&scr, 2);
        std::string png = capturePNG(hwnd, &scr);
        double s = scale();
        emit("overlay", { { "on", true }, { "shot", png.empty() ? "" : "data:image/png;base64," + base64(png) }, { "x", SIDEBAR }, { "y", TOOLBAR }, { "w", (p.right - p.left) / s }, { "h", (p.bottom - p.top) / s } });
        SetWindowPos(WKViewGetWindow(chrome), HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
    } else {
        emit("overlay", { { "on", menus > 0 } });
        layout();
    }
}

// ---- tabs
static void setLoading(Tab* t, bool on, const char* status)
{
    if (t->loading == on && on) return;
    t->loading = on;
    t->win->sync();
    ext::tabEvent("updated", t, { { "status", status } });
}
static void fetchFavicon(Tab* t)
{
    WKStringRef js = WKS("(() => { const l = document.querySelector('link[rel~=\"icon\"],link[rel=\"shortcut icon\"]'); return l ? l.href : (location.protocol.startsWith('http') ? location.origin + '/favicon.ico' : ''); })()");
    int id = t->id;
    WKPageEvaluateJavaScriptInMainFrame(t->page, js, (void*)(intptr_t)id, [](WKTypeRef r, WKErrorRef, void* ctx) {
        Tab* t = app.tabById((int)(intptr_t)ctx);
        if (!t || !r || WKGetTypeID(r) != WKStringGetTypeID()) return;
        std::string icon = S((WKStringRef)r);
        if (icon != t->favicon) { t->favicon = icon; t->win->sync(); ext::tabEvent("updated", t, { { "favIconUrl", icon } }); }
    });
    WKRelease(js);
}

static std::string errorPage(const std::string& url, const std::string& what)
{
    auto esc = [](std::string s) { std::string o; for (char c : s) { if (c == '<') o += "&lt;"; else if (c == '&') o += "&amp;"; else if (c == '"') o += "&quot;"; else o += c; } return o; };
    return "<!doctype html><meta charset=utf-8><title>Can't open this page</title><style>html,body{margin:0;height:100%;font:15px system-ui,'Segoe UI',sans-serif;color:#e4ece7;"
        "background:radial-gradient(ellipse at 50% 0%,#1b2a23,#0a0e0c 70%)}main{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:0 24px;text-align:center}"
        "h1{margin:0;font-weight:600}p{margin:0;color:#93a29a;max-width:560px;word-break:break-word}a{color:#8fb39b}</style><main><h1>Can't open this page</h1><p>"
        + esc(what) + "</p><p><a href=\"" + esc(url) + "\">Try again</a></p></main>";
}

static void downloadClient(WKDownloadRef d, Tab* t)
{
    WKDownloadClientV0 c = {};
    c.base = { 0, t ? t->win : nullptr };
    c.decideDestinationWithResponse = [](WKDownloadRef, WKURLResponseRef, WKStringRef suggested, const void*) -> WKStringRef {
        std::wstring name = W(S(suggested));
        for (auto& ch : name) if (wcschr(L"\\/:*?\"<>|", ch)) ch = L'_';
        if (name.empty()) name = L"download";
        std::wstring dir = downloadsDir(), path = dir + L"\\" + name;
        size_t dot = name.find_last_of(L'.');
        for (int i = 1; GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES; i++)
            path = dir + L"\\" + (dot == std::wstring::npos ? name + L" (" + std::to_wstring(i) + L")" : name.substr(0, dot) + L" (" + std::to_wstring(i) + L")" + name.substr(dot));
        return WKS(U(path));
    };
    c.didFinish = [](WKDownloadRef d, const void*) {
        WKURLRequestRef req = WKDownloadCopyRequest(d);
        WKRelease(req);
        ShellExecuteW(nullptr, L"open", downloadsDir().c_str(), nullptr, nullptr, SW_SHOWNORMAL);
    };
    c.didFailWithError = [](WKDownloadRef, WKErrorRef e, WKDataRef, const void* ci) {
        WKStringRef s = WKErrorCopyLocalizedDescription(e);
        std::wstring msg = L"The download failed: " + W(S(s));
        if (s) WKRelease(s);
        MessageBoxW(ci ? ((Win*)ci)->hwnd : nullptr, msg.c_str(), L"Quicksilver", MB_OK | MB_ICONWARNING);
    };
    WKDownloadSetClient(d, &c.base);
}

static WKPageRef createNewPage(WKPageRef, WKPageConfigurationRef conf, WKNavigationActionRef, WKWindowFeaturesRef, const void* ci);

static void setupPage(Tab* t)
{
    WKPageRef p = t->page;
    WKPageSetCustomBackingScaleFactor(p, t->win->scale());
    WKPageSetApplicationNameForUserAgent(p, WKS("Version/27.0 Safari/605.1.15"));

    WKPageNavigationClientV3 nav = {};
    nav.base = { 3, t };
    nav.decidePolicyForNavigationAction = [](WKPageRef, WKNavigationActionRef a, WKFramePolicyListenerRef l, WKTypeRef, const void* ci) {
        WKURLRequestRef req = WKNavigationActionCopyRequest(a);
        WKURLRef u = WKURLRequestCopyURL(req);
        std::string url = S(u);
        if (u) WKRelease(u);
        WKRelease(req);
        std::string scheme = url.substr(0, url.find(':'));
        for (auto& c : scheme) c = (char)tolower((unsigned char)c);
        static const char* web[] = { "http", "https", "file", "about", "data", "blob", "javascript", "" };
        if (std::find_if(std::begin(web), std::end(web), [&](const char* s) { return scheme == s; }) == std::end(web)) {
            WKFrameInfoRef target = WKNavigationActionCopyTargetFrameInfo(a);
            bool main = !target || WKFrameInfoGetIsMainFrame(target);
            if (target) WKRelease(target);
            WKFramePolicyListenerIgnore(l);
            Tab* t = (Tab*)ci;
            if (main && !t->win->priv) {
                std::wstring msg = L"Open this link in the app it belongs to?\n\n" + W(url.substr(0, 300));
                if (MessageBoxW(t->win->hwnd, msg.c_str(), L"Quicksilver", MB_YESNO | MB_ICONQUESTION) == IDYES) ShellExecuteW(nullptr, L"open", W(url).c_str(), nullptr, nullptr, SW_SHOWNORMAL);
            }
            return;
        }
        if (WKNavigationActionShouldPerformDownload(a)) WKFramePolicyListenerDownload(l);
        else WKFramePolicyListenerUse(l);
    };
    nav.decidePolicyForNavigationResponse = [](WKPageRef, WKNavigationResponseRef r, WKFramePolicyListenerRef l, WKTypeRef, const void*) {
        WKFrameInfoRef f = WKNavigationResponseCopyFrameInfo(r);
        bool main = WKFrameInfoGetIsMainFrame(f);
        WKRelease(f);
        if (WKNavigationResponseCanShowMIMEType(r) || !main) WKFramePolicyListenerUse(l);
        else WKFramePolicyListenerDownload(l);
    };
    nav.didStartProvisionalNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) { setLoading((Tab*)ci, true, "loading"); };
    nav.didCommitNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) {
        Tab* t = (Tab*)ci;
        t->favicon.clear();
        t->pendingURL.clear();
        t->win->sync();
        ext::tabEvent("updated", t, { { "url", t->url() } });
    };
    nav.didFinishNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) {
        Tab* t = (Tab*)ci;
        setLoading(t, false, "complete");
        fetchFavicon(t);
    };
    auto failed = [](WKPageRef p, WKNavigationRef, WKErrorRef e, WKTypeRef, const void* ci) {
        Tab* t = (Tab*)ci;
        setLoading(t, false, "complete");
        int code = WKErrorGetErrorCode(e);
        if (code == -999 || code == 102 || code == 204) return;
        WKURLRef fu = WKErrorCopyFailingURL(e);
        std::string url = S(fu);
        if (fu) WKRelease(fu);
        if (url.empty() || url.rfind("http", 0)) return;
        WKStringRef d = WKErrorCopyLocalizedDescription(e);
        std::string what = S(d);
        if (d) WKRelease(d);
        if (t->win->tor && !tor::ready()) what = "Tor isn't connected yet. " + what;
        WKStringRef html = WKS(errorPage(url, what.empty() ? "The connection failed (" + std::to_string(code) + ")." : what));
        WKURLRef base = WKU("about:blank"), unreachable = WKU(url);
        WKPageLoadAlternateHTMLString(p, html, base, unreachable);
        WKRelease(html); WKRelease(base); WKRelease(unreachable);
    };
    nav.didFailProvisionalNavigation = failed;
    nav.didFailNavigation = [](WKPageRef, WKNavigationRef, WKErrorRef, WKTypeRef, const void* ci) { setLoading((Tab*)ci, false, "complete"); };
    nav.didSameDocumentNavigation = [](WKPageRef, WKNavigationRef, WKSameDocumentNavigationType, WKTypeRef, const void* ci) {
        Tab* t = (Tab*)ci;
        t->win->sync();
        ext::tabEvent("updated", t, { { "url", t->url() } });
    };
    nav.navigationActionDidBecomeDownload = [](WKPageRef, WKNavigationActionRef, WKDownloadRef d, const void* ci) { downloadClient(d, (Tab*)ci); };
    nav.navigationResponseDidBecomeDownload = [](WKPageRef, WKNavigationResponseRef, WKDownloadRef d, const void* ci) { downloadClient(d, (Tab*)ci); };
    nav.contextMenuDidCreateDownload = [](WKPageRef, WKDownloadRef d, const void* ci) { downloadClient(d, (Tab*)ci); };
    nav.webProcessDidTerminate = [](WKPageRef p, WKProcessTerminationReason, const void*) { WKPageReload(p); };
    WKPageSetPageNavigationClient(p, &nav.base);

    WKPageStateClientV0 st = {};
    st.base = { 0, t };
    st.didChangeTitle = [](const void* ci) {
        Tab* t = (Tab*)ci;
        t->win->sync();
        ext::tabEvent("updated", t, { { "title", t->title() } });
    };
    st.didChangeActiveURL = [](const void* ci) { ((Tab*)ci)->win->sync(); };
    st.didChangeCanGoBack = st.didChangeCanGoForward = [](const void* ci) { ((Tab*)ci)->win->sync(); };
    WKPageSetPageStateClient(p, &st.base);

    WKPageUIClientV13 ui = {};
    ui.base = { 13, t };
    ui.createNewPage = createNewPage;
    ui.close = [](WKPageRef, const void* ci) { Tab* t = (Tab*)ci; onUI([id = t->id] { if (Tab* t = app.tabById(id)) t->win->close(t); }); };
    ui.runJavaScriptAlert = [](WKPageRef, WKStringRef text, WKFrameRef, WKSecurityOriginRef, WKPageRunJavaScriptAlertResultListenerRef l, const void* ci) {
        MessageBoxW(((Tab*)ci)->win->hwnd, W(S(text)).c_str(), L"Quicksilver", MB_OK);
        WKPageRunJavaScriptAlertResultListenerCall(l);
    };
    ui.runJavaScriptConfirm = [](WKPageRef, WKStringRef text, WKFrameRef, WKSecurityOriginRef, WKPageRunJavaScriptConfirmResultListenerRef l, const void* ci) {
        WKPageRunJavaScriptConfirmResultListenerCall(l, MessageBoxW(((Tab*)ci)->win->hwnd, W(S(text)).c_str(), L"Quicksilver", MB_OKCANCEL) == IDOK);
    };
    ui.runJavaScriptPrompt = [](WKPageRef, WKStringRef, WKStringRef def, WKFrameRef, WKSecurityOriginRef, WKPageRunJavaScriptPromptResultListenerRef l, const void*) {
        WKPageRunJavaScriptPromptResultListenerCall(l, def);
    };
    ui.runOpenPanel = [](WKPageRef, WKFrameRef, WKOpenPanelParametersRef params, WKOpenPanelResultListenerRef l, const void* ci) {
        bool multi = WKOpenPanelParametersGetAllowsMultipleFiles(params);
        std::vector<wchar_t> buf(65536, 0);
        OPENFILENAMEW of = { sizeof(of) };
        of.hwndOwner = ((Tab*)ci)->win->hwnd;
        of.lpstrFile = buf.data();
        of.nMaxFile = (DWORD)buf.size();
        of.Flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | (multi ? OFN_ALLOWMULTISELECT : 0);
        if (!GetOpenFileNameW(&of)) return WKOpenPanelResultListenerCancel(l);
        std::vector<std::wstring> files;
        std::wstring first = buf.data();
        const wchar_t* p = buf.data() + first.size() + 1;
        if (!*p) files.push_back(first);
        else for (; *p; p += wcslen(p) + 1) files.push_back(first + L"\\" + p);
        WKMutableArrayRef arr = WKMutableArrayCreate();
        for (auto& f : files) { WKURLRef u = WKU(fileURL(f)); WKArrayAppendItem(arr, u); WKRelease(u); }
        WKOpenPanelResultListenerChooseFiles(l, arr, nullptr);
        WKRelease(arr);
    };
    WKPageSetPageUIClient(p, &ui.base);

    WKPageInjectedBundleClientV0 ib = {};
    ib.base = { 0, t };
    ib.didReceiveMessageFromInjectedBundle = [](WKPageRef p, WKStringRef name, WKTypeRef body, const void*) {
        if (S(name) != "qs" || !body || WKGetTypeID(body) != WKStringGetTypeID()) return;
        json j = json::parse(S((WKStringRef)body), nullptr, false);
        if (j.is_object()) ext::fromBundle(p, j);
    };
    WKPageSetPageInjectedBundleClient(p, &ib.base);
}

static Tab* adoptView(Win* w, WKViewRef v, bool focus)
{
    Tab* t = new Tab;
    t->win = w;
    t->view = v;
    t->page = WKViewGetPage(v);
    t->id = g_nextId++;
    WKViewSetIsInWindow(v, true);
    ShowWindow(t->hwnd(), SW_HIDE);
    setupPage(t);
    w->tabs.push_back(t);
    ext::tabEvent("created", t);
    if (focus || !w->cur) w->select(t);
    w->sync();
    return t;
}

Tab* Win::newTab(const std::string& url, bool focus, WKPageConfigurationRef conf)
{
    WKPageConfigurationRef c = conf ? conf : WKPageConfigurationCreate();
    if (!conf) {
        WKPageConfigurationSetContext(c, app.context);
        WKPageConfigurationSetWebsiteDataStore(c, WKPageConfigurationGetWebsiteDataStore(pageConf));
        WKPageConfigurationSetPreferences(c, WKPageConfigurationGetPreferences(pageConf));
        WKUserContentControllerRef ucc = WKUserContentControllerCreate();
        if (!tor) { addBlocker(ucc); g_uccs.push_back(ucc); WKRetain(ucc); }
        WKPageConfigurationSetUserContentController(c, ucc);
        WKRelease(ucc);
    }
    RECT r = {};
    WKViewRef v = WKViewCreate(r, c, hwnd);
    if (!conf) WKRelease(c);
    Tab* t = adoptView(this, v, focus);
    std::string target = url.empty() ? app.newtab : url;
    if (tor && !tor::ready() && target != app.newtab) t->pendingURL = target;
    else {
        WKURLRef u = WKU(target);
        WKPageLoadURL(t->page, u);
        WKRelease(u);
    }
    return t;
}

static WKPageRef createNewPage(WKPageRef, WKPageConfigurationRef conf, WKNavigationActionRef, WKWindowFeaturesRef, const void* ci)
{
    Tab* opener = (Tab*)ci;
    RECT r = {};
    WKViewRef v = WKViewCreate(r, conf, opener->win->hwnd);
    Tab* t = adoptView(opener->win, v, true);
    WKRetain(t->page);
    return t->page;
}

void Win::select(Tab* t)
{
    ext::closePopup(this);
    cur = t;
    layout();
    ext::tabEvent("activated", t);
    std::string u = t->url();
    if (u.empty() || u == app.newtab) { SetFocus(WKViewGetWindow(chrome)); emit("focus-url", nullptr); }
    else SetFocus(t->hwnd());
    sync();
}

void Win::close(Tab* t)
{
    auto it = std::find(tabs.begin(), tabs.end(), t);
    if (it == tabs.end()) return;
    size_t i = it - tabs.begin();
    tabs.erase(it);
    ext::tabEvent("removed", t);
    ext::pageGone(t->page);
    if (cur == t) {
        cur = nullptr;
        if (!tabs.empty()) select(tabs[std::min(i, tabs.size() - 1)]);
    }
    WKPageClose(t->page);
    DestroyWindow(t->hwnd());
    WKRelease(t->view);
    delete t;
    if (tabs.empty()) DestroyWindow(hwnd);
    else sync();
}

// ---- keys, from the message loop before WebKit sees them
bool handleKey(Win* w, UINT msg, WPARAM vk)
{
    if (msg != WM_KEYDOWN && msg != WM_SYSKEYDOWN) return false;
    bool ctrl = GetKeyState(VK_CONTROL) < 0, shift = GetKeyState(VK_SHIFT) < 0, alt = GetKeyState(VK_MENU) < 0;
    Tab* t = w->cur;
    WKPageRef p = t ? t->page : nullptr;
    if (ctrl && !alt) {
        switch (vk) {
        case 'T': w->newTab(""); return true;
        case 'W': if (t) w->close(t); return true;
        case 'N': new Win(shift, false); app.wins.back()->newTab(""); return true;
        case 'L': SetFocus(WKViewGetWindow(w->chrome)); w->emit("focus-url", nullptr); return true;
        case 'R': if (p) WKPageReload(p); return true;
        case 'F': SetFocus(WKViewGetWindow(w->chrome)); w->emit("find", nullptr); return true;
        case 'E': if (shift && !w->priv) { SetFocus(WKViewGetWindow(w->chrome)); w->emit("ext-panel", nullptr); } return shift;
        case VK_TAB: {
            if (w->tabs.empty()) return true;
            size_t i = std::find(w->tabs.begin(), w->tabs.end(), t) - w->tabs.begin(), n = w->tabs.size();
            w->select(w->tabs[(i + (shift ? n - 1 : 1)) % n]);
            return true;
        }
        case VK_OEM_PLUS: case VK_ADD: if (p) WKPageSetPageZoomFactor(p, WKPageGetPageZoomFactor(p) * 1.1); return true;
        case VK_OEM_MINUS: case VK_SUBTRACT: if (p) WKPageSetPageZoomFactor(p, WKPageGetPageZoomFactor(p) / 1.1); return true;
        case '0': case VK_NUMPAD0: if (p) WKPageSetPageZoomFactor(p, 1); return true;
        }
    }
    if (alt && shift && vk == 'N') { tor::start(); (new Win(true, true))->newTab(""); return true; }
    if (alt && !ctrl && vk == VK_LEFT) { if (p) WKPageGoBack(p); return true; }
    if (alt && !ctrl && vk == VK_RIGHT) { if (p) WKPageGoForward(p); return true; }
    if (vk == VK_F5) { if (p) WKPageReload(p); return true; }
    if (vk == VK_F6) { SetFocus(WKViewGetWindow(w->chrome)); w->emit("focus-url", nullptr); return true; }
    if (vk == VK_F12 && p && !w->tor) { WKInspectorShow(WKPageGetInspector(p)); return true; }
    return false;
}

static void chromeMessage(WKScriptMessageRef msg, WKCompletionListenerRef reply, const void* ctx)
{
    Win* w = (Win*)ctx;
    if (reply) WKCompletionListenerComplete(reply, nullptr);
    if (std::find(app.wins.begin(), app.wins.end(), w) == app.wins.end()) return;
    WKTypeRef body = WKScriptMessageGetBody(msg);
    if (!body || WKGetTypeID(body) != WKStringGetTypeID()) return;
    json j = json::parse(S((WKStringRef)body), nullptr, false);
    if (!j.is_object()) return;
    std::string op = j.value("op", "");
    json a = j.contains("a") ? j["a"] : json();
    Tab* t = w->cur;
    WKPageRef p = t ? t->page : nullptr;
    auto astr = [&] { return a.is_string() ? a.get<std::string>() : std::string(); };
    if (op == "go") {
        std::string u = toUrl(astr());
        if (u.empty()) return;
        if (t) {
            if (w->tor && !tor::ready()) { t->pendingURL = u; w->sync(); return; }
            WKURLRef wu = WKU(u); WKPageLoadURL(p, wu); WKRelease(wu); SetFocus(t->hwnd());
        } else w->newTab(u);
    } else if (op == "back") { if (p) WKPageGoBack(p); }
    else if (op == "fwd") { if (p) WKPageGoForward(p); }
    else if (op == "reload") { if (p) { if (t->loading) WKPageStopLoading(p); else WKPageReload(p); } }
    else if (op == "new") w->newTab("");
    else if (op == "private") { (new Win(true, false))->newTab(""); }
    else if (op == "tor") { tor::start(); (new Win(true, true))->newTab(""); }
    else if (op == "select") { if (a.is_number_integer() && a.get<int>() < (int)w->tabs.size()) w->select(w->tabs[a.get<int>()]); }
    else if (op == "close") { if (a.is_number_integer() && a.get<int>() < (int)w->tabs.size()) w->close(w->tabs[a.get<int>()]); }
    else if (op == "engine") {
        for (auto& e : ENGINES) if (e.first == astr()) { app.prefs["engine"] = e.first; app.savePrefs(); app.refresh(); }
    } else if (op == "mode") { app.prefs["mode"] = astr() == "light" ? "light" : "dark"; app.savePrefs(); app.refresh(); }
    else if (op == "find") {
        if (!p) return;
        if (astr().empty()) WKPageHideFindUI(p);
        else { WKStringRef s = WKS(astr()); WKPageFindString(p, s, kWKFindOptionsCaseInsensitive | kWKFindOptionsWrapAround | kWKFindOptionsShowHighlight | kWKFindOptionsShowFindIndicator, 1000); WKRelease(s); }
    } else if (op == "update") checkUpdates(true);
    else if (op == "menu") w->overlay(a.is_boolean() && a.get<bool>());
    else if (op == "dismiss") ext::closePopup(w);
    else if (op == "ext-click" && a.is_object()) ext::click(w, a.value("id", ""), a.value("rect", json::object()));
    else if (op == "ext-folder") ext::addFolder(w);
    else if (op == "ext-store") { if (t) ext::addFromStore(w, t->url()); }
    else if (op == "ext-toggle" && a.is_object()) ext::setEnabled(a.value("id", ""), a.value("on", true));
    else if (op == "ext-remove") ext::remove(astr());
    else if (op == "ext-get") w->newTab("https://chromewebstore.google.com/");
}

// ---- updates from GitHub releases, used only if the SHA-256 GitHub lists matches
static bool newer(const std::string& a, const std::string& b)
{
    auto nums = [](const std::string& s) { std::vector<int> v; int cur = -1; for (char c : s) { if (isdigit((unsigned char)c)) cur = (cur < 0 ? 0 : cur * 10) + (c - '0'); else if (cur >= 0) { v.push_back(cur); cur = -1; } } if (cur >= 0) v.push_back(cur); return v; };
    auto x = nums(a), y = nums(b);
    for (size_t i = 0; i < std::max(x.size(), y.size()); i++) {
        int p = i < x.size() ? x[i] : 0, q = i < y.size() ? y[i] : 0;
        if (p != q) return p > q;
    }
    return false;
}
void checkUpdates(bool manual)
{
    long long now = (long long)time(nullptr);
    if (!manual && now - app.prefs.value("updateCheckedAt", 0LL) < 86400) return;
    app.prefs["updateCheckedAt"] = now;
    app.savePrefs();
    inThread([manual] {
        auto r = httpGet("https://api.github.com/repos/MercProjects/Quicksilver/releases/latest", { L"Accept: application/vnd.github+json" }, 4u << 20);
        json d = json::parse(r.body, nullptr, false);
        onUI([manual, r, d] {
            HWND owner = app.focused() ? app.focused()->hwnd : nullptr;
            if (r.status != 200 || !d.is_object()) {
                if (manual) MessageBoxW(owner, W("Quicksilver couldn't check for updates. " + (r.error.empty() ? "GitHub answered " + std::to_string(r.status) + "." : r.error)).c_str(), L"Quicksilver", MB_OK | MB_ICONWARNING);
                return;
            }
            std::string v = d.value("tag_name", ""), have = versionString();
            if (!v.empty() && v[0] == 'v') v.erase(0, 1);
            if (!newer(v, have)) { if (manual) MessageBoxW(owner, W("Quicksilver " + have + " is the newest version.").c_str(), L"Quicksilver", MB_OK | MB_ICONINFORMATION); return; }
            bool installed = GetFileAttributesW((appDir() + L"\\Uninstall Quicksilver.exe").c_str()) != INVALID_FILE_ATTRIBUTES;
            json asset;
            for (auto& a : d.value("assets", json::array()))
                if (installed && a.value("name", "") == "Quicksilver-Setup.exe") asset = a;
            std::string how = asset.is_null() ? "Get it from the download page." : "It downloads, installs and reopens by itself.";
            std::wstring text = W("Quicksilver " + v + " is out. You have " + have + ".\n\n" + how + "\n\n" + (asset.is_null() ? "Open the download page now?" : "Update now?"));
            if (MessageBoxW(owner, text.c_str(), L"Quicksilver", MB_YESNO | MB_ICONINFORMATION) != IDYES) return;
            if (asset.is_null()) { ShellExecuteW(nullptr, L"open", L"https://github.com/MercProjects/Quicksilver/releases/latest", nullptr, nullptr, SW_SHOWNORMAL); return; }
            std::string sha = asset.value("digest", "");
            if (sha.rfind("sha256:", 0) == 0) sha = sha.substr(7);
            if (sha.size() != 64) { MessageBoxW(owner, L"GitHub didn't list a checksum for the download, so it wasn't used.", L"Quicksilver", MB_OK | MB_ICONWARNING); return; }
            std::string url = asset.value("browser_download_url", "");
            long long size = asset.value("size", 0LL);
            inThread([url, sha, size] {
                auto r = httpGet(url, {}, 1u << 30);
                onUI([r, sha, size] {
                    HWND owner = app.focused() ? app.focused()->hwnd : nullptr;
                    if (r.status != 200) { MessageBoxW(owner, W("The download failed. " + r.error).c_str(), L"Quicksilver", MB_OK | MB_ICONWARNING); return; }
                    if ((long long)r.body.size() != size || sha256hex(r.body) != sha) { MessageBoxW(owner, L"The download doesn't match the release's checksum, so it wasn't used.", L"Quicksilver", MB_OK | MB_ICONWARNING); return; }
                    wchar_t tmp[MAX_PATH];
                    GetTempPathW(MAX_PATH, tmp);
                    std::wstring file = std::wstring(tmp) + L"Quicksilver-Setup.exe";
                    if (!writeText(file, r.body)) return;
                    ShellExecuteW(nullptr, L"open", file.c_str(), L"/S", nullptr, SW_SHOWNORMAL);
                    PostQuitMessage(0);
                });
            });
        });
    });
}

// ---- windows
static LRESULT CALLBACK winProc(HWND h, UINT m, WPARAM wp, LPARAM lp)
{
    Win* w = (Win*)GetWindowLongPtrW(h, GWLP_USERDATA);
    switch (m) {
    case WM_NCCREATE:
        SetWindowLongPtrW(h, GWLP_USERDATA, (LONG_PTR)((CREATESTRUCTW*)lp)->lpCreateParams);
        break;
    case WM_SIZE:
        if (w) w->layout();
        return 0;
    case WM_ACTIVATE:
        if (w && LOWORD(wp) != WA_INACTIVE) {
            if (!w->priv) app.last = w;
            if (w->cur) SetFocus(w->cur->hwnd());
        }
        break;
    case WM_DPICHANGED: {
        RECT* r = (RECT*)lp;
        SetWindowPos(h, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE);
        if (w) {
            WKPageSetCustomBackingScaleFactor(WKViewGetPage(w->chrome), w->scale());
            for (auto* t : w->tabs) WKPageSetCustomBackingScaleFactor(t->page, w->scale());
            w->layout();
        }
        return 0;
    }
    case WM_CLOSE:
        if (w) {
            while (!w->tabs.empty()) { if (w->tabs.size() == 1) { w->close(w->tabs[0]); return 0; } w->close(w->tabs.back()); }
        }
        DestroyWindow(h);
        return 0;
    case WM_DESTROY:
        if (w) {
            ext::closePopup(w);
            app.wins.erase(std::remove(app.wins.begin(), app.wins.end(), w), app.wins.end());
            if (app.last == w) app.last = nullptr;
            if (w->chrome) { WKPageClose(WKViewGetPage(w->chrome)); WKRelease(w->chrome); w->chrome = nullptr; }
            if (w->pageConf) WKRelease(w->pageConf);
            SetWindowLongPtrW(h, GWLP_USERDATA, 0);
            delete w;
        }
        if (app.wins.empty()) PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}
static LRESULT CALLBACK msgProc(HWND h, UINT m, WPARAM wp, LPARAM lp)
{
    if (m == WM_APP + 1) { runUIQueue(); return 0; }
    return DefWindowProcW(h, m, wp, lp);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE, LPWSTR, int)
{
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    OleInitialize(nullptr);

    // DONT FUCKING DELETE THIS
    // DONT FUCKING DELETE THIS
    // DONT FUCKING DELETE THIS
    if (GetFileAttributesW((appDir() + L"\\ui\\orange.png").c_str()) == INVALID_FILE_ATTRIBUTES) { MessageBoxW(nullptr, L"orange.png is missing", L"Quicksilver", MB_OK | MB_ICONERROR); return 1; }
    // DONT FUCKING DELETE THIS
    // DONT FUCKING DELETE THIS
    // DONT FUCKING DELETE THIS

    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    std::vector<std::string> urls;
    for (int i = 1; i < argc; i++) {
        std::wstring a = argv[i];
        if (a == L"--selftest" && i + 1 < argc) { app.selftest = true; app.selftestOut = argv[++i]; }
        else if (!a.empty() && a[0] != L'-') urls.push_back(U(a));
    }
    LocalFree(argv);

    WNDCLASSEXW wc = { sizeof(wc) };
    wc.lpfnWndProc = winProc;
    wc.hInstance = inst;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1));
    wc.lpszClassName = L"QuicksilverWindow";
    RegisterClassExW(&wc);
    WNDCLASSEXW mc = { sizeof(mc) };
    mc.lpfnWndProc = msgProc;
    mc.hInstance = inst;
    mc.lpszClassName = L"QuicksilverMessages";
    RegisterClassExW(&mc);
    g_msgWindow = CreateWindowExW(0, L"QuicksilverMessages", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, inst, nullptr);

    loadPrefs();
    app.newtab = fileURL(appDir() + L"\\ui\\newtab.html");

    WKWebsiteDataStoreConfigurationRef dsc = WKWebsiteDataStoreConfigurationCreate();
    std::wstring web = dataDir() + L"\\web";
    CreateDirectoryW(web.c_str(), nullptr);
    auto setDir = [&](void (*fn)(WKWebsiteDataStoreConfigurationRef, WKStringRef), const wchar_t* sub) { WKStringRef s = WKS(U(web + L"\\" + sub)); fn(dsc, s); WKRelease(s); };
    setDir(WKWebsiteDataStoreConfigurationSetGeneralStorageDirectory, L"storage");
    setDir(WKWebsiteDataStoreConfigurationSetLocalStorageDirectory, L"localstorage");
    setDir(WKWebsiteDataStoreConfigurationSetIndexedDBDatabaseDirectory, L"indexeddb");
    setDir(WKWebsiteDataStoreConfigurationSetMediaKeysStorageDirectory, L"mediakeys");
    WKStringRef cookies = WKS(U(web + L"\\cookies.db"));
    WKWebsiteDataStoreConfigurationSetCookieStorageFile(dsc, cookies);
    WKRelease(cookies);
    app.store = WKWebsiteDataStoreCreateWithConfiguration(dsc);
    WKRelease(dsc);

    ext::init();
    WKContextConfigurationRef cc = WKContextConfigurationCreate();
    WKStringRef bundle = WKS(U(appDir() + L"\\QuicksilverBundle.dll"));
    WKContextConfigurationSetInjectedBundlePath(cc, bundle);
    WKRelease(bundle);
    app.context = WKContextCreateWithConfiguration(cc);
    WKRelease(cc);
    WKContextSetInitializationUserDataForInjectedBundle(app.context, ext::bundleInitData());
    compileBlocker();

    Win* w = new Win(false, false);
    if (urls.empty()) w->newTab("");
    for (auto& u : urls) w->newTab(toUrl(u));
    if (app.selftest) selftestStart();
    else SetTimer(g_msgWindow, 1, 20000, [](HWND h, UINT, UINT_PTR id, DWORD) { KillTimer(h, id); checkUpdates(false); });

    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        if (msg.message == WM_KEYDOWN || msg.message == WM_SYSKEYDOWN) {
            if (Win* w = winOf(msg.hwnd); w && handleKey(w, msg.message, msg.wParam)) continue;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    tor::stop();
    OleUninitialize();
    return 0;
}
