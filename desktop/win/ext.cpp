// Chrome extensions on Windows: Quicksilver's own engine (the same one as on Linux, ext/api.js plus this native side).
// Extension pages are served from http://127.0.0.1:<port>/, one port per extension, so each has its own origin.
// Content scripts run in one isolated world per extension, set up by the injected bundle (bundle.cpp).
#include "qs.h"
#include <winsock2.h>
#include <ws2tcpip.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <algorithm>
#include <atomic>
#include <filesystem>
#include <mutex>
#include <random>
#include <regex>
#include <set>
#include <thread>
#include "match.h"

namespace fs = std::filesystem;

namespace ext {

struct Ext {
    std::string id;
    std::wstring path;
    json raw, manifest, messages = json::object();
    bool enabled = true;
    int port = 0;
    std::string origin, token;
    std::map<std::string, std::string> badge;   // tab id or "*" -> text
    std::string color = "#d93025", title, popup, icon;
    json iconPath;
    WKViewRef bg = nullptr;
    bool bgReady = false, installed = false;
    std::vector<std::function<void()>> bgQueue;
    json session = json::object();
    json sessionRules = json::array();
    SOCKET sock = INVALID_SOCKET;

    std::string name() const { return manifest.value("name", id); }
    json action() const
    {
        for (auto k : { "action", "browser_action", "page_action" })
            if (manifest.contains(k) && manifest[k].is_object()) return manifest[k];
        return json::object();
    }
    bool hasAction() const { return manifest.contains("action") || manifest.contains("browser_action") || manifest.contains("page_action"); }
    std::wstring file(const std::string& rel) const
    {
        std::string r = rel.substr(0, rel.find_first_of("?#"));
        while (!r.empty() && (r[0] == '/' || r[0] == '\\')) r.erase(0, 1);
        std::error_code ec;
        fs::path base = fs::weakly_canonical(fs::path(path), ec), p = fs::weakly_canonical(fs::path(path) / fs::u8path(r), ec);
        if (ec) return {};
        auto b = base.wstring(), s = p.wstring();
        if (s.size() <= b.size() || s.compare(0, b.size(), b) || (s[b.size()] != L'\\' && s[b.size()] != L'/')) return {};
        return fs::is_regular_file(p, ec) ? s : std::wstring();
    }
};

static std::map<std::string, Ext*> g_exts;
static std::string g_api;
static std::map<WKPageRef, std::string> g_popupPage;    // popup page -> ext id
struct Popup { HWND hwnd = nullptr; WKViewRef view = nullptr; std::string id; Win* win = nullptr; RECT anchor = {}; };
static std::map<Win*, Popup> g_popups;
static HWND g_hidden = nullptr;
static std::map<int, std::function<void(json, std::string)>> g_pending;
static int g_nextCall = 1;
struct PortEnd { WKPageRef page = nullptr; std::string world; };
static std::map<std::string, std::pair<PortEnd, PortEnd>> g_ports;

static std::wstring extDir() { std::wstring d = dataDir() + L"\\extensions"; CreateDirectoryW(d.c_str(), nullptr); return d; }
static std::wstring registryFile() { return dataDir() + L"\\extensions.json"; }
static std::wstring storageFile(const std::string& id) { std::wstring d = dataDir() + L"\\extstore"; CreateDirectoryW(d.c_str(), nullptr); return d + L"\\" + W(id) + L".json"; }

static std::string letters(const std::string& hex)
{
    std::string o;
    for (size_t i = 0; i < 32 && i < hex.size(); i++) o += "abcdefghijklmnop"[isdigit((unsigned char)hex[i]) ? hex[i] - '0' : tolower(hex[i]) - 'a' + 10];
    return o;
}
static std::string unbase64(const std::string& in)
{
    std::string out;
    int val = 0, bits = -8;
    for (unsigned char c : in) {
        const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        const char* p = strchr(t, c);
        if (!p || !c) continue;
        val = (val << 6) + int(p - t);
        bits += 6;
        if (bits >= 0) { out += char((val >> bits) & 0xFF); bits -= 8; }
    }
    return out;
}
static std::string idFor(const json& raw, const std::wstring& folder)
{
    if (raw.contains("key") && raw["key"].is_string()) return letters(sha256hex(unbase64(raw["key"].get<std::string>())));
    std::wstring low = folder;
    for (auto& c : low) c = towlower(c);
    return letters(sha256hex(U(low)));
}

static json localize(const json& o, const json& msgs)
{
    if (o.is_object()) { json r = json::object(); for (auto& [k, v] : o.items()) r[k] = localize(v, msgs); return r; }
    if (o.is_array()) { json r = json::array(); for (auto& v : o) r.push_back(localize(v, msgs)); return r; }
    if (o.is_string()) {
        std::string s = o.get<std::string>();
        static const std::regex re(R"(__MSG_(\w+)__)");
        std::string out;
        std::sregex_iterator it(s.begin(), s.end(), re), end;
        size_t last = 0;
        for (; it != end; ++it) {
            out += s.substr(last, it->position() - last);
            std::string k = (*it)[1];
            for (auto& c : k) c = (char)tolower((unsigned char)c);
            if (msgs.contains(k) && msgs[k].is_object()) out += msgs[k].value("message", "");
            last = it->position() + it->length();
        }
        return out + s.substr(last);
    }
    return o;
}

static std::string lang()
{
    wchar_t b[LOCALE_NAME_MAX_LENGTH] = {};
    GetUserDefaultLocaleName(b, LOCALE_NAME_MAX_LENGTH);
    std::string l = U(b);
    return l.empty() ? "en-US" : l;
}

static Ext* load(const std::wstring& folder, bool enabled)
{
    std::wstring dir = folder;
    if (!fs::exists(fs::path(dir) / L"manifest.json")) return nullptr;
    json raw = json::parse(readText(dir + L"\\manifest.json"), nullptr, false);
    if (!raw.is_object()) return nullptr;
    Ext* e = new Ext;
    e->path = dir;
    e->raw = raw;
    std::string l = lang(), under = l;
    std::replace(under.begin(), under.end(), '-', '_');
    std::vector<std::string> want = { raw.value("default_locale", "en"), l.substr(0, l.find('-')), under };
    for (auto& lc : want) {
        json m = json::parse(readText(dir + L"\\_locales\\" + W(lc) + L"\\messages.json"), nullptr, false);
        if (m.is_object())
            for (auto& [k, v] : m.items()) { std::string lk = k; for (auto& c : lk) c = (char)tolower((unsigned char)c); e->messages[lk] = v; }
    }
    e->manifest = localize(raw, e->messages);
    e->id = idFor(raw, dir);
    e->enabled = enabled;
    std::random_device rd;
    for (int i = 0; i < 16; i++) e->token += "0123456789abcdef"[rd() & 15];
    e->popup = e->action().value("default_popup", "");
    return e;
}

// ---- serving extension files
static const char* ctype(const std::wstring& f)
{
    std::wstring x = fs::path(f).extension().wstring();
    for (auto& c : x) c = towlower(c);
    static const std::map<std::wstring, const char*> m = { { L".html", "text/html" }, { L".htm", "text/html" }, { L".js", "text/javascript" }, { L".mjs", "text/javascript" },
        { L".css", "text/css" }, { L".json", "application/json" }, { L".svg", "image/svg+xml" }, { L".png", "image/png" }, { L".jpg", "image/jpeg" }, { L".jpeg", "image/jpeg" },
        { L".gif", "image/gif" }, { L".webp", "image/webp" }, { L".ico", "image/x-icon" }, { L".woff", "font/woff" }, { L".woff2", "font/woff2" }, { L".ttf", "font/ttf" },
        { L".otf", "font/otf" }, { L".wasm", "application/wasm" }, { L".txt", "text/plain" }, { L".map", "application/json" }, { L".mp3", "audio/mpeg" }, { L".ogg", "audio/ogg" },
        { L".wav", "audio/wav" }, { L".mp4", "video/mp4" }, { L".webm", "video/webm" } };
    auto it = m.find(x);
    return it == m.end() ? "application/octet-stream" : it->second;
}
static std::string config(Ext* e, const std::string& ctx, const std::string& token)
{
    json c = { { "id", e->id }, { "token", token }, { "ctx", ctx }, { "manifest", e->manifest }, { "messages", e->messages }, { "lang", lang() }, { "base", e->origin + "/" }, { "os", "win" } };
    std::string s = g_api;
    size_t at = s.find("__QS_CONFIG__");
    if (at != std::string::npos) s.replace(at, 13, c.dump());
    return s;
}
static std::string injectApi(const std::string& html, const std::string& ctx)
{
    std::string tag = "<script src=\"/__qs/api.js?ctx=" + ctx + "\"></script>";
    std::smatch m;
    for (auto* re : { R"(<head[^>]*>)", R"(<html[^>]*>)", R"(<!doctype[^>]*>)" }) {
        if (std::regex_search(html, m, std::regex(re, std::regex::icase))) return html.substr(0, m.position() + m.length()) + tag + html.substr(m.position() + m.length());
    }
    return tag + html;
}
static std::string backgroundHtml(Ext* e)
{
    json b = e->manifest.value("background", json::object());
    if (b.contains("page")) {
        std::wstring f = e->file(b.value("page", ""));
        return f.empty() ? "<!doctype html>" : injectApi(readText(f), "background");
    }
    std::string s = "<!doctype html><html><head><meta charset=\"utf-8\"><script src=\"/__qs/api.js?ctx=background\"></script>";
    if (b.contains("service_worker")) {
        std::string sw = b.value("service_worker", "");
        while (!sw.empty() && sw[0] == '/') sw.erase(0, 1);
        s += std::string("<script") + (b.value("type", "") == "module" ? " type=\"module\"" : "") + " src=\"/" + sw + "\"></script>";
    }
    for (auto& sc : b.value("scripts", json::array())) {
        std::string p = sc.get<std::string>();
        while (!p.empty() && p[0] == '/') p.erase(0, 1);
        s += "<script src=\"/" + p + "\"></script>";
    }
    return s + "</head><body></body></html>";
}
static std::string pctDecode(const std::string& s)
{
    std::string o;
    for (size_t i = 0; i < s.size(); i++) {
        if (s[i] == '%' && i + 2 < s.size()) { o += (char)std::stoi(s.substr(i + 1, 2), nullptr, 16); i += 2; }
        else o += s[i];
    }
    return o;
}
static std::mutex g_serveMutex;
static void respond(SOCKET c, const std::string& path, Ext* e)
{
    std::string status = "200 OK", type = "text/html", body;
    std::string p = pctDecode(path.substr(0, path.find('?')));
    std::string query = path.find('?') == std::string::npos ? "" : path.substr(path.find('?') + 1);
    {
        std::lock_guard<std::mutex> l(g_serveMutex);
        if (p == "/__qs/api.js") { type = "text/javascript"; body = config(e, query.find("ctx=background") != std::string::npos ? "background" : "page", ""); }
        else if (p == "/_generated_background_page.html") body = backgroundHtml(e);
        else {
            std::wstring f = e->file(p == "/" ? "index.html" : p);
            if (f.empty()) { status = "404 Not Found"; type = "text/plain"; body = "Not found"; }
            else {
                body = readText(f);
                type = ctype(f);
                if (type == "text/html") body = injectApi(body, "page");
            }
        }
    }
    std::string head = "HTTP/1.1 " + status + "\r\nContent-Type: " + type + "\r\nContent-Length: " + std::to_string(body.size()) +
        "\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n";
    send(c, head.data(), (int)head.size(), 0);
    for (size_t at = 0; at < body.size();) {
        int n = send(c, body.data() + at, (int)std::min<size_t>(body.size() - at, 1 << 20), 0);
        if (n <= 0) break;
        at += n;
    }
}
static void serveLoop()
{
    for (;;) {
        fd_set set;
        FD_ZERO(&set);
        std::vector<std::pair<SOCKET, Ext*>> socks;
        {
            std::lock_guard<std::mutex> l(g_serveMutex);
            for (auto& [id, e] : g_exts) if (e->sock != INVALID_SOCKET) { FD_SET(e->sock, &set); socks.push_back({ e->sock, e }); }
        }
        if (socks.empty()) { Sleep(200); continue; }
        timeval tv = { 0, 200000 };
        if (select(0, &set, nullptr, nullptr, &tv) <= 0) continue;
        for (auto& [s, e] : socks) {
            if (!FD_ISSET(s, &set)) continue;
            SOCKET c = accept(s, nullptr, nullptr);
            if (c == INVALID_SOCKET) continue;
            std::thread([c, e = e] {
                DWORD to = 10000;
                setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, (const char*)&to, sizeof(to));
                std::string req;
                char buf[4096];
                while (req.find("\r\n\r\n") == std::string::npos && req.size() < 65536) {
                    int n = recv(c, buf, sizeof(buf), 0);
                    if (n <= 0) break;
                    req.append(buf, n);
                }
                size_t sp1 = req.find(' '), sp2 = req.find(' ', sp1 + 1);
                if (sp1 != std::string::npos && sp2 != std::string::npos && req.compare(0, sp1, "GET") == 0) respond(c, req.substr(sp1 + 1, sp2 - sp1 - 1), e);
                shutdown(c, SD_SEND);
                closesocket(c);
            }).detach();
        }
    }
}
static bool listenOn(Ext* e, int preferred)
{
    for (int tries = 0; tries < 200; tries++) {
        int port = preferred + tries;
        if (port > 64000) port = 30000 + (port % 30000);
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        sockaddr_in a = {};
        a.sin_family = AF_INET;
        a.sin_port = htons((u_short)port);
        inet_pton(AF_INET, "127.0.0.1", &a.sin_addr);
        BOOL excl = TRUE;
        setsockopt(s, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, (const char*)&excl, sizeof(excl));
        if (bind(s, (sockaddr*)&a, sizeof(a)) == 0 && listen(s, 32) == 0) {
            e->sock = s;
            e->port = port;
            e->origin = "http://127.0.0.1:" + std::to_string(port);
            return true;
        }
        closesocket(s);
    }
    return false;
}

// ---- registry and storage
static json registry() { json r = json::parse(readText(registryFile()), nullptr, false); return r.is_object() ? r : json::object(); }
static void save()
{
    json r = json::object();
    for (auto& [id, e] : g_exts) r[id] = { { "path", U(e->path) }, { "enabled", e->enabled }, { "port", e->port } };
    writeText(registryFile(), r.dump(1));
}
// declarativeNetRequest: which static rulesets are on and the dynamic rules, kept per extension.
static std::wstring dnrFile(const std::string& id) { std::wstring d = dataDir() + L"\\extdnr"; CreateDirectoryW(d.c_str(), nullptr); return d + L"\\" + W(id) + L".json"; }
static json dnrState(Ext* e) { json s = json::parse(readText(dnrFile(e->id)), nullptr, false); return s.is_object() ? s : json::object(); }
static json staticRulesets(Ext* e) { return e->manifest.value("declarative_net_request", json::object()).value("rule_resources", json::array()); }
static std::vector<std::string> enabledRulesets(Ext* e)
{
    json st = dnrState(e);
    std::vector<std::string> on;
    if (st.contains("enabled") && st["enabled"].is_array()) { for (auto& i : st["enabled"]) if (i.is_string()) on.push_back(i.get<std::string>()); }
    else for (auto& r : staticRulesets(e)) if (r.value("enabled", false) && r.contains("id")) on.push_back(r["id"].get<std::string>());
    return on;
}
static json dnrPlan(Ext* e)
{
    json files = json::array();
    auto on = enabledRulesets(e);
    for (auto& r : staticRulesets(e)) {
        if (!r.contains("id") || std::find(on.begin(), on.end(), r["id"].get<std::string>()) == on.end()) continue;
        std::wstring p = e->file(r.value("path", ""));
        if (!p.empty()) files.push_back(U(p));
    }
    json rules = dnrState(e).value("dynamic", json::array());
    for (auto& r : e->sessionRules) rules.push_back(r);
    return { { "files", files }, { "rules", rules } };
}
static json trackers()
{
    static json list;
    if (list.is_null()) {
        list = json::array();
        json raw = json::parse(readText(appDir() + L"\\ui\\blocklist.json"), nullptr, false);
        if (raw.is_array()) for (auto& h : raw) if (h.is_string()) list.push_back(h.get<std::string>().substr(0, h.get<std::string>().find('/')));
    }
    return list;
}

static json storage(Ext* e) { json s = json::parse(readText(storageFile(e->id)), nullptr, false); return s.is_object() ? s : json::object(); }

// ---- the plan for the injected bundle
// The sites an extension declared it may reach, as { scheme, host, sub } where an empty host with sub means any host.
static json hostPerms(Ext* e)
{
    json hosts = json::array();
    std::vector<std::string> pats;
    for (auto k : { "permissions", "host_permissions" })
        for (auto& p : e->manifest.value(k, json::array())) if (p.is_string()) pats.push_back(p.get<std::string>());
    for (auto& p : pats) {
        if (p == "<all_urls>" || p.rfind("*://*/", 0) == 0) { hosts.push_back({ { "scheme", "http" }, { "host", "" }, { "sub", true } }); hosts.push_back({ { "scheme", "https" }, { "host", "" }, { "sub", true } }); continue; }
        std::smatch m;
        if (!std::regex_match(p, m, std::regex(R"(^(\*|https?|wss?)://([^/]*)/.*$)"))) continue;
        std::string scheme = m[1], host = m[2];
        bool sub = host.rfind("*.", 0) == 0 || host == "*";
        if (sub) host = host == "*" ? "" : host.substr(2);
        for (auto sc : scheme == "*" ? std::vector<std::string>{ "http", "https" } : std::vector<std::string>{ scheme }) hosts.push_back({ { "scheme", sc }, { "host", host }, { "sub", sub } });
    }
    return hosts;
}
static bool permitted(const json& hosts, const std::string& url)
{
    std::smatch m;
    if (!std::regex_match(url, m, std::regex(R"(^(https?)://([^/?#:]+)(:\d+)?([/?#].*)?$)", std::regex::icase))) return false;
    std::string scheme = m[1], host = m[2];
    for (auto& c : scheme) c = (char)tolower((unsigned char)c);
    for (auto& c : host) c = (char)tolower((unsigned char)c);
    for (auto& h : hosts) {
        if (h.value("scheme", "") != scheme) continue;
        std::string want = h.value("host", "");
        bool sub = h.value("sub", false);
        if ((sub && want.empty()) || host == want || (sub && host.size() > want.size() && host.compare(host.size() - want.size() - 1, std::string::npos, "." + want) == 0)) return true;
    }
    return false;
}

static json plan()
{
    json exts = json::array();
    for (auto& [id, e] : g_exts) {
        if (!e->enabled) continue;
        json scripts = json::array();
        for (auto& cs : e->manifest.value("content_scripts", json::array())) {
            json js = json::array(), css = json::array();
            for (auto& f : cs.value("js", json::array())) { std::wstring p = e->file(f.get<std::string>()); if (!p.empty()) js.push_back({ { "path", U(p) }, { "url", e->origin + "/" + f.get<std::string>() } }); }
            for (auto& f : cs.value("css", json::array())) { std::wstring p = e->file(f.get<std::string>()); if (!p.empty()) css.push_back(U(p)); }
            scripts.push_back({ { "matches", cs.value("matches", json::array()) }, { "exclude", cs.value("exclude_matches", json::array()) }, { "js", js }, { "css", css },
                { "all", cs.value("all_frames", false) }, { "start", cs.value("run_at", "") == "document_start" }, { "main", cs.value("world", "") == "MAIN" } });
        }
        exts.push_back({ { "id", id }, { "origin", e->origin }, { "shim", config(e, "content", e->token) }, { "scripts", scripts }, { "dnr", dnrPlan(e) } });
    }
    return { { "exts", exts }, { "trackers", trackers() } };
}
WKTypeRef bundleInitData() { return WKS(plan().dump()); }
static void pushPlan()
{
    if (!app.context) return;
    WKStringRef n = WKS("plan"), b = WKS(plan().dump());
    WKContextPostMessageToInjectedBundle(app.context, n, b);
    WKRelease(n); WKRelease(b);
}

// ---- running code in pages
static void js(WKPageRef page, const std::string& world, const std::string& code, std::function<void(json, std::string)> done = nullptr)
{
    int id = g_nextCall++;
    if (done) g_pending[id] = done;
    if (world.empty()) {
        WKStringRef s = WKS("return JSON.stringify(await (async () => {\n" + code + "\n})() ?? null);");
        WKMutableDictionaryRef args = WKMutableDictionaryCreate();
        WKPageCallAsyncJavaScript(page, s, args, nullptr, (void*)(intptr_t)id, [](WKTypeRef r, WKErrorRef err, void* ctx) {
            auto it = g_pending.find((int)(intptr_t)ctx);
            if (it == g_pending.end()) return;
            auto fn = it->second;
            g_pending.erase(it);
            if (err) { WKStringRef d = WKErrorCopyLocalizedDescription(err); std::string m = S(d); if (d) WKRelease(d); return fn(nullptr, m.empty() ? "Script error" : m); }
            std::string text;
            json v = scriptResult(r, text) ? json::parse(text, nullptr, false) : json();
            fn(v.is_discarded() ? json() : v, "");
        });
        WKRelease(s); WKRelease(args);
        return;
    }
    WKStringRef n = WKS("qs"), b = WKS(json({ { "k", "eval" }, { "id", id }, { "w", world }, { "code", code } }).dump());
    WKPagePostMessageToInjectedBundle(page, n, b);
    WKRelease(n); WKRelease(b);
}

static std::vector<WKPageRef> extPages(Ext* e)
{
    std::vector<WKPageRef> out;
    for (auto& [p, id] : g_popupPage) if (id == e->id) out.push_back(p);
    for (auto* t : app.allTabs()) if (t->url().rfind(e->origin + "/", 0) == 0) out.push_back(t->page);
    return out;
}
static WKPageRef bgPage(Ext* e) { return e->bg ? WKViewGetPage(e->bg) : nullptr; }

static void emitExt(Ext* e, const std::string& path, const json& args, bool bgOnly = false, bool content = false)
{
    std::string body = "if (globalThis.__qsext) __qsext.emit(" + json(path).dump() + ", " + args.dump() + ");";
    if (WKPageRef bp = bgPage(e)) {
        if (e->bgReady) js(bp, "", body);
        else e->bgQueue.push_back([bp, body] { js(bp, "", body); });
    }
    if (!bgOnly) for (auto p : extPages(e)) js(p, "", body);
    if (content)
        for (auto* t : app.allTabs()) js(t->page, e->id, body);
}
static void emitAll(const std::string& path, const json& args)
{
    for (auto& [id, e] : g_exts) if (e->enabled) emitExt(e, path, args);
}

// ---- tabs as extensions see them
static json tabInfo(Tab* t)
{
    Win* w = t->win;
    int index = (int)(std::find(w->tabs.begin(), w->tabs.end(), t) - w->tabs.begin());
    RECT r = {};
    GetClientRect(t->hwnd(), &r);
    json i = { { "id", t->id }, { "index", index }, { "windowId", w->id }, { "active", w->cur == t }, { "highlighted", w->cur == t }, { "selected", w->cur == t },
        { "pinned", false }, { "incognito", w->priv }, { "url", t->url() }, { "title", t->title() }, { "status", t->loading ? "loading" : "complete" },
        { "audible", WKPageIsPlayingAudio(t->page) }, { "mutedInfo", { { "muted", false } } }, { "discarded", false }, { "autoDiscardable", true }, { "groupId", -1 },
        { "width", r.right }, { "height", r.bottom } };
    if (!t->favicon.empty()) i["favIconUrl"] = t->favicon;
    return i;
}
static json winInfo(Win* w, bool populate)
{
    RECT r;
    GetWindowRect(w->hwnd, &r);
    json j = { { "id", w->id }, { "focused", GetForegroundWindow() == w->hwnd }, { "incognito", w->priv }, { "type", "normal" }, { "state", IsZoomed(w->hwnd) ? "maximized" : "normal" },
        { "alwaysOnTop", false }, { "left", r.left }, { "top", r.top }, { "width", r.right - r.left }, { "height", r.bottom - r.top } };
    if (populate) { json ts = json::array(); for (auto* t : w->tabs) ts.push_back(tabInfo(t)); j["tabs"] = ts; }
    return j;
}
static Tab* currentTab() { Win* w = app.focused(); return w ? w->cur : nullptr; }

void tabEvent(const char* kind, Tab* t, const json& extra)
{
    if (!t || t->win->priv || g_exts.empty()) return;
    json i = tabInfo(t);
    std::string k = kind;
    if (k == "created") emitAll("tabs.onCreated", { i });
    else if (k == "updated") emitAll("tabs.onUpdated", { t->id, extra, i });
    else if (k == "activated") emitAll("tabs.onActivated", { { { "tabId", t->id }, { "windowId", t->win->id } } });
    else if (k == "removed") emitAll("tabs.onRemoved", { t->id, { { "windowId", t->win->id }, { "isWindowClosing", false } } });
}

// ---- messaging between contexts
static void sendToExtension(Ext* e, const json& msg, const json& sender, WKPageRef from, std::function<void(json)> ok, std::function<void(std::string)> fail)
{
    auto targets = std::make_shared<std::vector<WKPageRef>>();
    if (WKPageRef bp = bgPage(e); bp && bp != from) targets->push_back(bp);
    for (auto p : extPages(e)) if (p != from) targets->push_back(p);
    std::string body = "if (!globalThis.__qsext) return {none: true}; return await __qsext.dispatch(" + msg.dump() + ", " + sender.dump() + ");";
    auto step = std::make_shared<std::function<void(size_t)>>();
    *step = [=](size_t i) {
        if (i >= targets->size()) return fail("Could not establish connection. Receiving end does not exist.");
        WKPageRef p = (*targets)[i];
        auto run = [=] { js(p, "", body, [=](json r, std::string err) { if (!err.empty() || !r.is_object() || r.value("none", false)) (*step)(i + 1); else ok(r.contains("v") ? r["v"] : json()); }); };
        if (p == bgPage(e) && !e->bgReady) e->bgQueue.push_back(run); else run();
    };
    (*step)(0);
}

static std::string absUrl(Ext* e, const std::string& u)
{
    if (std::regex_search(u, std::regex(R"(^[a-zA-Z][a-zA-Z0-9+.-]*:)"))) return u;
    std::string r = u;
    while (!r.empty() && r[0] == '/') r.erase(0, 1);
    return e->origin + "/" + r;
}

static std::string iconData(Ext* e, const json& override_ = json())
{
    json icons = !override_.is_null() ? override_ : e->action().contains("default_icon") ? e->action()["default_icon"] : e->manifest.value("icons", json::object());
    std::string file;
    if (icons.is_string()) file = icons.get<std::string>();
    else if (icons.is_object() && !icons.empty()) {
        int best = -1;
        for (auto& [k, v] : icons.items()) {
            int s = atoi(k.c_str());
            if (best < 0 || std::abs(s - 32) < std::abs(best - 32)) { best = s; file = v.get<std::string>(); }
        }
    }
    std::wstring f = e->file(file);
    if (f.empty()) return "";
    return std::string("data:") + ctype(f) + ";base64," + base64(readText(f));
}

static void api(Ext* e, const std::string& ctx, WKPageRef page, Tab* tab, const json& sender, const std::string& m, const json& a, std::function<void(json)> ok, std::function<void(std::string)> fail)
{
    auto A = [&](size_t i, json d = nullptr) -> json { return a.is_array() && a.size() > i && !a[i].is_null() ? a[i] : d; };
    if (m == "storage.get") {
        std::string area = A(0, "local");
        json all = storage(e), data = area == "session" ? e->session : all.value(area == "sync" ? "local" : area, json::object());
        json keys = A(1), out = json::object();
        if (keys.is_null()) out = data;
        else if (keys.is_string()) { if (data.contains(keys.get<std::string>())) out[keys.get<std::string>()] = data[keys.get<std::string>()]; }
        else if (keys.is_array()) { for (auto& k : keys) if (k.is_string() && data.contains(k.get<std::string>())) out[k.get<std::string>()] = data[k.get<std::string>()]; }
        else if (keys.is_object()) { for (auto& [k, d] : keys.items()) out[k] = data.contains(k) ? data[k] : d; }
        return ok(out);
    }
    if (m == "storage.set" || m == "storage.remove" || m == "storage.clear") {
        std::string area = A(0, "local"), name = area == "sync" ? "local" : area;
        json all = storage(e);
        json& data = area == "session" ? e->session : all[name];
        if (!data.is_object()) data = json::object();
        json changes = json::object();
        if (m == "storage.set") {
            json items = A(1, json::object());
            for (auto& [k, v] : items.items()) {
                changes[k] = data.contains(k) ? json{ { "oldValue", data[k] }, { "newValue", v } } : json{ { "newValue", v } };
                data[k] = v;
            }
        } else {
            std::vector<std::string> keys;
            if (m == "storage.clear") for (auto& [k, v] : data.items()) keys.push_back(k);
            else if (A(1).is_string()) keys.push_back(A(1).get<std::string>());
            else for (auto& k : A(1, json::array())) if (k.is_string()) keys.push_back(k.get<std::string>());
            for (auto& k : keys) if (data.contains(k)) { changes[k] = { { "oldValue", data[k] } }; data.erase(k); }
        }
        if (area != "session") writeText(storageFile(e->id), all.dump());
        ok(nullptr);
        if (!changes.empty()) emitExt(e, "storage.onChanged", { changes, area }, false, true);
        return;
    }
    if (m.rfind("dnr.", 0) == 0) {
        std::string f = m.substr(4);
        auto filtered = [&](const json& rules) {
            json ids = A(0, json::object()).value("ruleIds", json());
            if (!ids.is_array()) return rules;
            json out = json::array();
            for (auto& r : rules) if (std::find(ids.begin(), ids.end(), r.value("id", 0)) != ids.end()) out.push_back(r);
            return out;
        };
        auto update = [&](json rules, std::function<void(json)> store) {
            json o = A(0, json::object());
            std::set<int> drop;
            for (auto& i : o.value("removeRuleIds", json::array())) if (i.is_number_integer()) drop.insert(i.get<int>());
            json kept = json::array();
            std::set<int> ids;
            for (auto& r : rules) if (!drop.count(r.value("id", 0))) { kept.push_back(r); ids.insert(r.value("id", 0)); }
            for (auto& r : o.value("addRules", json::array())) {
                if (!r.is_object() || !r.contains("id") || !r["id"].is_number_integer() || r["id"].get<int>() < 1) return fail("Rule with id " + (r.is_object() ? r.value("id", json()).dump() : std::string("?")) + " is invalid.");
                if (!ids.insert(r["id"].get<int>()).second) return fail("Rule with id " + std::to_string(r["id"].get<int>()) + " does not have a unique ID.");
                if (!r.contains("action") || !r["action"].is_object() || !r["action"].contains("type")) return fail("Rule with id " + std::to_string(r["id"].get<int>()) + " is missing an action.");
                kept.push_back(r);
            }
            store(kept);
            pushPlan();
            ok(nullptr);
        };
        if (f == "getEnabledRulesets") return ok(enabledRulesets(e));
        if (f == "updateEnabledRulesets") {
            json o = A(0, json::object());
            auto on = enabledRulesets(e);
            std::set<std::string> known;
            for (auto& r : staticRulesets(e)) if (r.contains("id")) known.insert(r["id"].get<std::string>());
            for (auto k : { "disableRulesetIds", "enableRulesetIds" })
                for (auto& i : o.value(k, json::array())) if (!i.is_string() || !known.count(i.get<std::string>())) return fail("Invalid ruleset id: " + i.dump() + ".");
            for (auto& i : o.value("disableRulesetIds", json::array())) on.erase(std::remove(on.begin(), on.end(), i.get<std::string>()), on.end());
            for (auto& i : o.value("enableRulesetIds", json::array())) if (std::find(on.begin(), on.end(), i.get<std::string>()) == on.end()) on.push_back(i.get<std::string>());
            json st = dnrState(e);
            st["enabled"] = on;
            writeText(dnrFile(e->id), st.dump());
            pushPlan();
            return ok(nullptr);
        }
        if (f == "getDynamicRules") return ok(filtered(dnrState(e).value("dynamic", json::array())));
        if (f == "getSessionRules") return ok(filtered(e->sessionRules));
        if (f == "updateDynamicRules") return update(dnrState(e).value("dynamic", json::array()), [&](json r) { json st = dnrState(e); st["dynamic"] = r; writeText(dnrFile(e->id), st.dump()); });
        if (f == "updateSessionRules") return update(e->sessionRules, [&](json r) { e->sessionRules = r; });
        if (f == "isRegexSupported") {
            try { std::regex(A(0, json::object()).value("regex", ""), std::regex::ECMAScript); return ok({ { "isSupported", true } }); }
            catch (...) { return ok({ { "isSupported", false }, { "reason", "syntaxError" } }); }
        }
        if (f == "getAvailableStaticRuleCount") return ok(300000);
        if (f == "getMatchedRules") return ok({ { "rulesMatchedInfo", json::array() } });
        if (f == "setExtensionActionOptions" || f == "testMatchOutcome") return ok(f == "testMatchOutcome" ? json{ { "matchedRules", json::array() } } : json());
        return fail("declarativeNetRequest." + f + " is not available");
    }
    if (m == "runtime.sendMessage") return sendToExtension(e, A(0), sender, page, ok, fail);
    if (m == "net.fetch") {
        // An extension page's request to another site, made here because WebKit can't grant it cross-origin access.
        std::string url = A(0, ""), method = A(1, "GET");
        json hosts = hostPerms(e);
        if (ctx == "content" || !permitted(hosts, url)) return fail("Failed to fetch");
        for (auto& c : method) c = (char)toupper((unsigned char)c);
        std::vector<std::pair<std::string, std::string>> headers;
        static const std::set<std::string> forbidden = { "host", "content-length", "cookie", "cookie2", "connection", "keep-alive", "transfer-encoding", "te", "upgrade", "trailer", "origin", "referer", "proxy-authorization" };
        for (auto& h : A(2, json::array())) {
            if (!h.is_array() || h.size() != 2 || !h[0].is_string() || !h[1].is_string()) continue;
            std::string k = h[0].get<std::string>(), lk = k;
            for (auto& c : lk) c = (char)tolower((unsigned char)c);
            if (forbidden.count(lk) || lk.rfind("sec-", 0) == 0 || lk.rfind("proxy-", 0) == 0) continue;
            headers.push_back({ k, h[1].get<std::string>() });
        }
        headers.push_back({ "Origin", "chrome-extension://" + e->id });
        std::string body = A(3).is_string() ? unbase64(A(3).get<std::string>()) : std::string();
        inThread([=] {
            auto r = httpRequest(method, url, headers, body, 64u << 20, [hosts](const std::string& next) { return permitted(hosts, next); });
            onUI([=] {
                if (r.status == 0 || !r.error.empty()) return fail("Failed to fetch");
                json hs = json::array();
                for (auto& [k, v] : r.headers) hs.push_back({ k, v });
                ok({ { "status", r.status }, { "statusText", r.statusText }, { "url", r.url }, { "headers", hs }, { "body", base64(r.body) } });
            });
        });
        return;
    }
    if (m == "tabs.sendMessage") {
        Tab* t = A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : nullptr;
        if (!t) return fail("No tab with id: " + A(0).dump());
        std::string body = "if (!globalThis.__qsext) throw new Error('none'); return await __qsext.dispatch(" + A(1).dump() + ", " + sender.dump() + ");";
        return js(t->page, e->id, body, [=](json r, std::string err) {
            if (!err.empty() || !r.is_object() || r.value("none", false)) fail("Could not establish connection. Receiving end does not exist.");
            else ok(r.contains("v") ? r["v"] : json());
        });
    }
    if (m == "port.open") {
        std::string pid = A(0, ""), name = A(1, "");
        PortEnd me = { page, ctx == "content" ? e->id : "" };
        std::vector<PortEnd> targets;
        if (!A(2).is_null()) { if (Tab* t = app.tabById(A(2).get<int>())) targets.push_back({ t->page, e->id }); }
        else {
            if (WKPageRef bp = bgPage(e); bp && bp != page) targets.push_back({ bp, "" });
            for (auto p : extPages(e)) if (p != page) targets.push_back({ p, "" });
        }
        std::string body = "return globalThis.__qsext ? __qsext.portOpen(" + json(pid).dump() + ", " + json(name).dump() + ", " + sender.dump() + ") : false;";
        auto step = std::make_shared<std::function<void(size_t)>>();
        *step = [=](size_t i) {
            if (i >= targets.size()) return fail("Could not establish connection. Receiving end does not exist.");
            PortEnd t = targets[i];
            auto run = [=] { js(t.page, t.world, body, [=](json r, std::string err) { if (err.empty() && r == true) { g_ports[pid] = { me, t }; ok(nullptr); } else (*step)(i + 1); }); };
            if (t.page == bgPage(e) && !e->bgReady) e->bgQueue.push_back(run); else run();
        };
        return (*step)(0);
    }
    if (m == "port.post" || m == "port.close") {
        std::string pid = A(0, "");
        auto it = g_ports.find(pid);
        if (it != g_ports.end()) {
            PortEnd o = it->second.first.page == page ? it->second.second : it->second.first;
            if (m == "port.post") js(o.page, o.world, "if (globalThis.__qsext) __qsext.portMessage(" + json(pid).dump() + ", " + A(1).dump() + ");");
            else { g_ports.erase(it); js(o.page, o.world, "if (globalThis.__qsext) __qsext.portClosed(" + json(pid).dump() + ");"); }
        }
        return ok(nullptr);
    }
    if (m == "runtime.openOptionsPage") {
        std::string o = e->manifest.value("options_ui", json::object()).value("page", e->manifest.value("options_page", ""));
        if (!o.empty()) { Win* w = app.focused(); if (w) w->newTab(absUrl(e, o)); }
        return ok(nullptr);
    }
    if (m == "runtime.reload") return ok(nullptr);
    if (m == "tabs.query") {
        json q = A(0, json::object()), out = json::array();
        Win* fw = app.focused();
        for (auto* t : app.allTabs()) {
            json i = tabInfo(t);
            if (q.contains("active") && q["active"].is_boolean() && i["active"] != q["active"]) continue;
            if ((q.value("currentWindow", false) || q.value("lastFocusedWindow", false)) && t->win != fw) continue;
            if (q.contains("windowId") && q["windowId"].is_number_integer() && q["windowId"] != -2 && i["windowId"] != q["windowId"]) continue;
            if (q.contains("windowId") && q["windowId"] == -2 && t->win != fw) continue;
            if (q.contains("status") && q["status"].is_string() && i["status"] != q["status"]) continue;
            if (q.contains("url")) { json pats = q["url"].is_string() ? json::array({ q["url"] }) : q["url"]; if (!qsmatch::any(pats, i["url"].get<std::string>())) continue; }
            if (q.contains("title") && q["title"].is_string() && !qsmatch::glob(q["title"].get<std::string>(), i["title"].get<std::string>())) continue;
            out.push_back(i);
        }
        return ok(out);
    }
    if (m == "tabs.get") { Tab* t = A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : nullptr; return t ? ok(tabInfo(t)) : fail("No tab with id: " + A(0).dump()); }
    if (m == "tabs.getCurrent") { Tab* t = tab; for (auto* x : app.allTabs()) if (x->page == page) t = x; return ok(t && ctx != "content" ? tabInfo(t) : json()); }
    if (m == "tabs.create") {
        json p = A(0, json::object());
        Win* w = app.focused();
        std::string url = p.contains("url") && p["url"].is_string() ? absUrl(e, p["url"].get<std::string>()) : "";
        if (!w) { w = new Win(false, false); }
        Tab* t = w->newTab(url, p.value("active", true));
        return ok(tabInfo(t));
    }
    if (m == "tabs.update") {
        Tab* t = A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : currentTab();
        json p = A(1, json::object());
        if (!t) return fail("No tab");
        if (p.contains("url") && p["url"].is_string()) { WKURLRef u = WKU(absUrl(e, p["url"].get<std::string>())); WKPageLoadURL(t->page, u); WKRelease(u); }
        if (p.value("active", false) || p.value("highlighted", false)) { t->win->select(t); SetForegroundWindow(t->win->hwnd); }
        if (p.contains("muted")) WKPageSetMuted(t->page, p.value("muted", false) ? kWKMediaAudioMuted : kWKMediaNoneMuted);
        return ok(tabInfo(t));
    }
    if (m == "tabs.remove") {
        json ids = A(0).is_array() ? A(0) : json::array({ A(0) });
        for (auto& i : ids) if (i.is_number_integer()) if (Tab* t = app.tabById(i.get<int>())) t->win->close(t);
        return ok(nullptr);
    }
    if (m == "tabs.reload") {
        Tab* t = A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : currentTab();
        if (t) { if (A(1, json::object()).value("bypassCache", false)) WKPageReloadFromOrigin(t->page); else WKPageReload(t->page); }
        return ok(nullptr);
    }
    if (m == "tabs.duplicate") { Tab* t = A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : nullptr; return ok(t ? tabInfo(t->win->newTab(t->url())) : json()); }
    if (m == "tabs.executeScript" || m == "tabs.insertCSS" || m == "scripting.executeScript" || m == "scripting.insertCSS") {
        bool v3 = m.rfind("scripting.", 0) == 0;
        json d = v3 ? A(0, json::object()) : A(1, json::object());
        Tab* t = v3 ? (d.contains("target") ? app.tabById(d["target"].value("tabId", -1)) : nullptr) : (A(0).is_number_integer() ? app.tabById(A(0).get<int>()) : currentTab());
        if (!t) return fail("No tab");
        std::string code;
        auto files = v3 ? d.value("files", json::array()) : (d.contains("file") ? json::array({ d["file"] }) : json::array());
        for (auto& f : files) if (f.is_string()) { std::wstring p = e->file(f.get<std::string>()); if (!p.empty()) code += readText(p) + "\n;\n"; }
        if (m.find("insertCSS") != std::string::npos) {
            std::string css = d.value(v3 ? "css" : "code", "") + code;
            return js(t->page, e->id, "const s = document.createElement('style'); s.textContent = " + json(css).dump() + "; (document.head || document.documentElement).append(s);", [=](json, std::string) { ok(nullptr); });
        }
        std::string body;
        if (!v3) body = "return [ (0, eval)(" + json(d.value("code", "") + code).dump() + ") ];";
        else if (d.contains("func")) body = "return [{frameId: 0, result: await (" + d.value("func", "") + ")(..." + d.value("args", json::array()).dump() + ")}];";
        else body = "return [{frameId: 0, result: (0, eval)(" + json(code).dump() + ")}];";
        std::string world = d.value("world", "") == "MAIN" ? "" : e->id;
        return js(t->page, world, body, [=](json r, std::string err) { if (!err.empty()) fail(err); else ok(r); });
    }
    if (m == "tabs.captureVisibleTab") {
        Win* w = app.focused();
        if (!w || !w->cur) return fail("No tab to capture");
        RECT r = w->pageRect();
        MapWindowPoints(w->hwnd, nullptr, (POINT*)&r, 2);
        std::string png = capturePNG(w->hwnd, &r);
        return png.empty() ? fail("Couldn't capture the tab") : ok("data:image/png;base64," + base64(png));
    }
    if (m == "windows.getAll") { json out = json::array(); bool pop = A(0, json::object()).value("populate", false); for (auto* w : app.wins) if (!w->priv) out.push_back(winInfo(w, pop)); return ok(out); }
    if (m == "windows.get" || m == "windows.getCurrent" || m == "windows.getLastFocused") {
        Win* w = tab ? tab->win : app.focused();
        if (m == "windows.get" && A(0).is_number_integer()) for (auto* x : app.wins) if (x->id == A(0).get<int>()) w = x;
        bool pop = false;
        for (auto& x : a) if (x.is_object() && x.value("populate", false)) pop = true;
        return ok(w ? winInfo(w, pop) : json());
    }
    if (m == "windows.create") {
        json p = A(0, json::object());
        json urls = p.contains("url") ? (p["url"].is_string() ? json::array({ p["url"] }) : p["url"]) : json::array();
        Win* w = new Win(false, false);
        if (urls.empty()) w->newTab("");
        for (auto& u : urls) if (u.is_string()) w->newTab(absUrl(e, u.get<std::string>()), w->tabs.empty());
        return ok(winInfo(w, true));
    }
    if (m == "windows.remove") { for (auto* w : app.wins) if (A(0).is_number_integer() && w->id == A(0).get<int>()) { PostMessageW(w->hwnd, WM_CLOSE, 0, 0); break; } return ok(nullptr); }
    if (m.rfind("action.", 0) == 0) {
        std::string op = m.substr(7);
        json d = A(0, json::object());
        std::string key = d.contains("tabId") && d["tabId"].is_number_integer() ? std::to_string(d["tabId"].get<int>()) : "*";
        Tab* cur = currentTab();
        json result;
        if (op == "setBadgeText") e->badge[key] = d.contains("text") && d["text"].is_string() ? d["text"].get<std::string>() : "";
        else if (op == "getBadgeText") { std::string k = key != "*" ? key : cur ? std::to_string(cur->id) : "*"; result = e->badge.count(k) ? e->badge[k] : e->badge["*"]; }
        else if (op == "setBadgeBackgroundColor") {
            json c = d.value("color", json("#d93025"));
            if (c.is_array() && c.size() >= 3) e->color = "rgba(" + c[0].dump() + "," + c[1].dump() + "," + c[2].dump() + "," + std::to_string((c.size() > 3 ? c[3].get<double>() : 255) / 255.0) + ")";
            else if (c.is_string()) e->color = c.get<std::string>();
        } else if (op == "setTitle") e->title = d.value("title", "");
        else if (op == "getTitle") result = e->title.empty() ? e->action().value("default_title", e->name()) : e->title;
        else if (op == "setPopup") e->popup = d.value("popup", "");
        else if (op == "getPopup") result = e->popup.empty() ? "" : absUrl(e, e->popup);
        else if (op == "setIcon") { if (d.contains("path") && !d["path"].is_null()) { e->iconPath = d["path"]; e->icon = iconData(e, e->iconPath); } }
        else if (op == "openPopup") { if (Win* w = app.focused()) click(w, e->id, json::object()); }
        app.refresh();
        return ok(result);
    }
    if (m == "notifications.create") {
        json o = A(1, json::object());
        std::string id = A(0).is_string() ? A(0).get<std::string>() : std::to_string(GetTickCount64());
        NOTIFYICONDATAW n = { sizeof(n) };
        n.hWnd = app.focused() ? app.focused()->hwnd : nullptr;
        n.uFlags = NIF_INFO | NIF_ICON;
        n.hIcon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(1));
        wcsncpy_s(n.szInfoTitle, W(o.value("title", e->name())).c_str(), _TRUNCATE);
        wcsncpy_s(n.szInfo, W(o.value("message", "")).c_str(), _TRUNCATE);
        Shell_NotifyIconW(NIM_ADD, &n);
        Shell_NotifyIconW(NIM_MODIFY, &n);
        SetTimer(nullptr, 0, 8000, [](HWND, UINT, UINT_PTR id, DWORD) { KillTimer(nullptr, id); NOTIFYICONDATAW n = { sizeof(n) }; n.hWnd = app.focused() ? app.focused()->hwnd : nullptr; Shell_NotifyIconW(NIM_DELETE, &n); });
        return ok(id);
    }
    if (m == "downloads.download") {
        json o = A(0, json::object());
        if (o.contains("url") && o["url"].is_string()) { if (Win* w = app.focused()) w->newTab(o["url"].get<std::string>(), false); }
        return ok((int)(GetTickCount64() % 2147483647));
    }
    fail(m + " is not supported in Quicksilver yet");
}

void fromBundle(WKPageRef page, const json& msg)
{
    std::string k = msg.value("k", "");
    if (k == "done") {
        auto it = g_pending.find(msg.value("id", 0));
        if (it == g_pending.end()) return;
        auto fn = it->second;
        g_pending.erase(it);
        json v = json::parse(msg.value("v", "null"), nullptr, false);
        return fn(v.is_discarded() ? json() : v, msg.contains("e") && msg["e"].is_string() ? msg["e"].get<std::string>() : "");
    }
    if (k != "call") return;
    std::string world = msg.value("w", ""), url = msg.value("url", "");
    json f = msg.value("f", json(0)), cb = msg.value("cb", json(0));
    auto reply = [page, f, cb, world](json v, std::string err) {
        json r = { { "k", "reply" }, { "f", f }, { "w", world }, { "cb", cb }, { "v", v.dump() } };
        if (!err.empty()) r["e"] = err;
        WKStringRef n = WKS("qs"), b = WKS(r.dump());
        WKPagePostMessageToInjectedBundle(page, n, b);
        WKRelease(n); WKRelease(b);
    };
    if (msg.value("h", "") != "qsext") return reply(nullptr, "Not available");
    Ext* e = nullptr;
    std::string ctx;
    Tab* tab = nullptr;
    for (auto* t : app.allTabs(true)) if (t->page == page) tab = t;
    if (!world.empty()) {
        auto it = g_exts.find(world);
        if (it != g_exts.end()) e = it->second;
        ctx = "content";
        if (!tab || tab->win->priv) e = nullptr;
    } else {
        std::string origin = url.substr(0, url.find('/', url.find("://") + 3));
        for (auto& [id, x] : g_exts) if (x->origin == origin) e = x;
        if (e) ctx = page == bgPage(e) ? "background" : "page";
    }
    if (!e || !e->enabled) return reply(nullptr, "This extension is turned off.");
    json sender = { { "id", e->id }, { "url", url } };
    if (ctx == "content" && tab) {
        sender["tab"] = tabInfo(tab);
        sender["frameId"] = msg.value("main", true) ? 0 : 1;
        sender["origin"] = url.substr(0, url.find('/', url.find("://") + 3));
    }
    json call = msg.value("msg", json::object());
    api(e, ctx, page, ctx == "content" ? tab : nullptr, sender, call.value("m", ""), call.value("a", json::array()),
        [reply](json v) { reply(v, ""); }, [reply](std::string err) { reply(nullptr, err); });
}

void pageGone(WKPageRef page)
{
    for (auto it = g_ports.begin(); it != g_ports.end();) {
        auto& [a, b] = it->second;
        if (a.page == page || b.page == page) {
            PortEnd o = a.page == page ? b : a;
            std::string pid = it->first;
            it = g_ports.erase(it);
            if (o.page != page) js(o.page, o.world, "if (globalThis.__qsext) __qsext.portClosed(" + json(pid).dump() + ");");
        } else ++it;
    }
}

// ---- background pages
static void startBackground(Ext* e)
{
    json b = e->manifest.value("background", json::object());
    if (e->bg || !e->enabled || !(b.contains("service_worker") || b.contains("scripts") || b.contains("page"))) return;
    WKPageConfigurationRef c = WKPageConfigurationCreate();
    WKPageConfigurationSetContext(c, app.context);
    WKPageConfigurationSetWebsiteDataStore(c, app.store);
    RECT r = { 0, 0, 10, 10 };
    e->bg = WKViewCreate(r, c, g_hidden);
    WKRelease(c);
    e->bgReady = false;
    WKPageRef p = WKViewGetPage(e->bg);
    WKPageNavigationClientV1 nav = {};
    nav.base = { 1, e };
    nav.didFinishNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) {
        Ext* e = (Ext*)ci;
        if (e->bgReady) return;
        e->bgReady = true;
        if (e->installed) emitExt(e, "runtime.onInstalled", { { { "reason", "install" } } }, true);
        else emitExt(e, "runtime.onStartup", json::array(), true);
        e->installed = false;
        auto q = std::move(e->bgQueue);
        e->bgQueue.clear();
        for (auto& f : q) f();
        selftestNote("background:" + e->id, "ready");
    };
    nav.webProcessDidTerminate = [](WKPageRef, WKProcessTerminationReason, const void* ci) {
        Ext* e = (Ext*)ci;
        std::string id = e->id;
        onUI([id] {
            auto it = g_exts.find(id);
            if (it == g_exts.end() || !it->second->bg) return;
            Ext* e = it->second;
            WKPageClose(WKViewGetPage(e->bg));
            WKRelease(e->bg);
            e->bg = nullptr;
            startBackground(e);
        });
    };
    WKPageSetPageNavigationClient(p, &nav.base);
    WKPageInjectedBundleClientV0 ib = {};
    ib.base = { 0, e };
    ib.didReceiveMessageFromInjectedBundle = [](WKPageRef p, WKStringRef name, WKTypeRef body, const void*) {
        if (S(name) != "qs" || !body || WKGetTypeID(body) != WKStringGetTypeID()) return;
        json j = json::parse(S((WKStringRef)body), nullptr, false);
        if (j.is_object()) fromBundle(p, j);
    };
    WKPageSetPageInjectedBundleClient(p, &ib.base);
    WKURLRef u = WKU(e->origin + "/_generated_background_page.html");
    WKPageLoadURL(p, u);
    WKRelease(u);
}
static void stopBackground(Ext* e)
{
    if (!e->bg) return;
    pageGone(WKViewGetPage(e->bg));
    WKPageClose(WKViewGetPage(e->bg));
    DestroyWindow(WKViewGetWindow(e->bg));
    WKRelease(e->bg);
    e->bg = nullptr;
    e->bgReady = false;
}

// ---- toolbar
json list(Win* w)
{
    std::string tid = w && w->cur ? std::to_string(w->cur->id) : "";
    json out = json::array();
    for (auto& [id, e] : g_exts) {
        if (e->icon.empty()) e->icon = iconData(e);
        std::string badge = e->badge.count(tid) ? e->badge[tid] : e->badge.count("*") ? e->badge["*"] : "";
        out.push_back({ { "id", id }, { "name", e->name() }, { "enabled", e->enabled }, { "icon", e->icon }, { "badge", badge }, { "color", e->color },
            { "title", e->title.empty() ? e->action().value("default_title", e->name()) : e->title }, { "button", e->hasAction() } });
    }
    std::sort(out.begin(), out.end(), [](const json& x, const json& y) { return x["name"].get<std::string>() < y["name"].get<std::string>(); });
    return out;
}
std::string note() { return ""; }

static LRESULT CALLBACK popupProc(HWND h, UINT m, WPARAM wp, LPARAM lp)
{
    if (m == WM_ACTIVATE && LOWORD(wp) == WA_INACTIVE) {
        for (auto& [w, p] : g_popups) if (p.hwnd == h) { Win* win = w; onUI([win] { closePopup(win); }); break; }
    }
    if (m == WM_SIZE) {
        for (auto& [w, p] : g_popups) if (p.hwnd == h && p.view) MoveWindow(WKViewGetWindow(p.view), 0, 0, LOWORD(lp), HIWORD(lp), TRUE);
        return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}
static void fitPopup(Win* w)
{
    auto it = g_popups.find(w);
    if (it == g_popups.end()) return;
    WKStringRef s = WKS("JSON.stringify([Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0), Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)])");
    WKPageEvaluateJavaScriptInMainFrame(WKViewGetPage(it->second.view), s, w, [](WKTypeRef r, WKErrorRef, void* ctx) {
        Win* w = (Win*)ctx;
        auto it = g_popups.find(w);
        std::string text;
        if (it == g_popups.end() || !scriptResult(r, text)) return;
        json sz = json::parse(text, nullptr, false);
        if (!sz.is_array() || sz.size() < 2) return;
        double s = w->scale();
        int cw = (int)(std::clamp(sz[0].get<double>(), 120.0, 800.0) * s), ch = (int)(std::clamp(sz[1].get<double>(), 40.0, 600.0) * s);
        RECT a = it->second.anchor;
        RECT wa;
        SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0);
        int x = std::max<int>(wa.left + 8, std::min<int>(a.right - cw, wa.right - cw - 8));
        SetWindowPos(it->second.hwnd, HWND_TOPMOST, x, a.bottom + (int)(6 * s), cw, ch, SWP_NOACTIVATE);
    });
    WKRelease(s);
}
static void openPopup(Win* w, Ext* e, const json& rect)
{
    closePopup(w);
    static bool reg = false;
    if (!reg) {
        WNDCLASSEXW wc = { sizeof(wc) };
        wc.lpfnWndProc = popupProc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.lpszClassName = L"QuicksilverPopup";
        wc.hbrBackground = (HBRUSH)GetStockObject(WHITE_BRUSH);
        wc.style = CS_DROPSHADOW;
        RegisterClassExW(&wc);
        reg = true;
    }
    double s = w->scale();
    RECT a;
    if (rect.is_object() && rect.contains("x")) a = { (LONG)(rect.value("x", 0) * s), (LONG)(rect.value("y", 0) * s), (LONG)((rect.value("x", 0) + rect.value("width", 32)) * s), (LONG)((rect.value("y", 0) + rect.value("height", 32)) * s) };
    else { RECT c; GetClientRect(w->hwnd, &c); a = { c.right - (LONG)(60 * s), (LONG)(8 * s), c.right - (LONG)(28 * s), (LONG)(40 * s) }; }
    MapWindowPoints(w->hwnd, nullptr, (POINT*)&a, 2);
    Popup p;
    p.win = w;
    p.id = e->id;
    p.anchor = a;
    p.hwnd = CreateWindowExW(WS_EX_TOOLWINDOW, L"QuicksilverPopup", L"", WS_POPUP | WS_BORDER, a.right - (int)(320 * s), a.bottom + (int)(6 * s), (int)(320 * s), (int)(200 * s), w->hwnd, nullptr, GetModuleHandleW(nullptr), nullptr);
    WKPageConfigurationRef c = WKPageConfigurationCreate();
    WKPageConfigurationSetContext(c, app.context);
    WKPageConfigurationSetWebsiteDataStore(c, app.store);
    RECT vr = { 0, 0, (LONG)(320 * s), (LONG)(200 * s) };
    p.view = WKViewCreate(vr, c, p.hwnd);
    WKRelease(c);
    WKViewSetIsInWindow(p.view, true);
    WKPageRef page = WKViewGetPage(p.view);
    WKPageSetCustomBackingScaleFactor(page, s);
    g_popupPage[page] = e->id;
    WKPageNavigationClientV1 nav = {};
    nav.base = { 1, w };
    nav.didFinishNavigation = [](WKPageRef, WKNavigationRef, WKTypeRef, const void* ci) {
        Win* w = (Win*)ci;
        fitPopup(w);
        for (int ms : { 150, 500, 1200 }) SetTimer(nullptr, 0, ms, [](HWND, UINT, UINT_PTR id, DWORD) { KillTimer(nullptr, id); for (auto& [w, p] : g_popups) fitPopup(w); });
    };
    WKPageSetPageNavigationClient(page, &nav.base);
    WKPageInjectedBundleClientV0 ib = {};
    ib.base = { 0, nullptr };
    ib.didReceiveMessageFromInjectedBundle = [](WKPageRef p, WKStringRef name, WKTypeRef body, const void*) {
        if (S(name) != "qs" || !body || WKGetTypeID(body) != WKStringGetTypeID()) return;
        json j = json::parse(S((WKStringRef)body), nullptr, false);
        if (j.is_object()) fromBundle(p, j);
    };
    WKPageSetPageInjectedBundleClient(page, &ib.base);
    WKPageUIClientV13 ui = {};
    ui.base = { 13, w };
    ui.createNewPage = [](WKPageRef, WKPageConfigurationRef, WKNavigationActionRef a, WKWindowFeaturesRef, const void* ci) -> WKPageRef {
        WKURLRequestRef req = WKNavigationActionCopyRequest(a);
        WKURLRef u = WKURLRequestCopyURL(req);
        std::string url = S(u);
        WKRelease(u); WKRelease(req);
        Win* w = (Win*)ci;
        onUI([w, url] { if (std::find(app.wins.begin(), app.wins.end(), w) != app.wins.end()) { closePopup(w); w->newTab(url); } });
        return nullptr;
    };
    ui.close = [](WKPageRef, const void* ci) { Win* w = (Win*)ci; onUI([w] { closePopup(w); }); };
    WKPageSetPageUIClient(page, &ui.base);
    g_popups[w] = p;
    std::string pop = e->popup;
    while (!pop.empty() && pop[0] == '/') pop.erase(0, 1);
    WKURLRef u = WKU(e->origin + "/" + pop);
    WKPageLoadURL(page, u);
    WKRelease(u);
    ShowWindow(p.hwnd, SW_SHOW);
    SetFocus(WKViewGetWindow(p.view));
    selftestNote("popup", e->id);
}
bool closePopup(Win* w)
{
    auto it = g_popups.find(w);
    if (it == g_popups.end()) return false;
    Popup p = it->second;
    g_popups.erase(it);
    WKPageRef page = WKViewGetPage(p.view);
    g_popupPage.erase(page);
    pageGone(page);
    WKPageClose(page);
    WKRelease(p.view);
    DestroyWindow(p.hwnd);
    if (std::find(app.wins.begin(), app.wins.end(), w) != app.wins.end()) w->emit("overlay", { { "on", w->menus > 0 } });
    return true;
}
void click(Win* w, const std::string& id, const json& rect)
{
    auto it = g_exts.find(id);
    if (it == g_exts.end() || !it->second->enabled) return;
    Ext* e = it->second;
    if (g_popups.count(w) && g_popups[w].id == id) { closePopup(w); return; }
    if (!e->popup.empty()) openPopup(w, e, rect);
    else if (w->cur) emitExt(e, "action.onClicked", { tabInfo(w->cur) }, true);
}

// ---- installing
static void addExt(Ext* e, bool installed)
{
    json reg = registry();
    int preferred = reg.contains(e->id) ? reg[e->id].value("port", 0) : 0;
    if (!preferred) { unsigned h = 0; for (char c : e->id) h = h * 31 + c; preferred = 30000 + (int)(h % 30000); }
    {
        std::lock_guard<std::mutex> l(g_serveMutex);
        if (Ext* old = g_exts.count(e->id) ? g_exts[e->id] : nullptr) {
            stopBackground(old);
            e->sock = old->sock; e->port = old->port; e->origin = old->origin;
            old->sock = INVALID_SOCKET;
            delete old;
        } else if (!listenOn(e, preferred)) { delete e; return; }
        g_exts[e->id] = e;
    }
    e->installed = installed;
    save();
    pushPlan();
    startBackground(e);
    app.refresh();
}
void install(const std::wstring& folder, bool enabled)
{
    std::wstring f = folder;
    if (!fs::exists(fs::path(f) / L"manifest.json")) {
        std::vector<std::wstring> inner;
        std::error_code ec;
        for (auto& d : fs::directory_iterator(f, ec)) if (d.is_directory() && fs::exists(d.path() / L"manifest.json")) inner.push_back(d.path().wstring());
        if (inner.size() != 1) { MessageBoxW(app.focused() ? app.focused()->hwnd : nullptr, L"That folder has no manifest.json. Pick the folder the extension's manifest.json is in.", L"Quicksilver", MB_OK | MB_ICONWARNING); return; }
        f = inner[0];
    }
    if (Ext* e = load(f, enabled)) addExt(e, true);
}
void addFolder(Win* w)
{
    IFileOpenDialog* d = nullptr;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&d)))) return;
    DWORD o = 0;
    d->GetOptions(&o);
    d->SetOptions(o | FOS_PICKFOLDERS);
    d->SetTitle(L"Load unpacked extension");
    if (SUCCEEDED(d->Show(w->hwnd))) {
        IShellItem* it = nullptr;
        if (SUCCEEDED(d->GetResult(&it))) {
            PWSTR p = nullptr;
            it->GetDisplayName(SIGDN_FILESYSPATH, &p);
            if (p) { install(p); CoTaskMemFree(p); }
            it->Release();
        }
    }
    d->Release();
}

static const std::regex STORE(R"(^https://(?:chromewebstore\.google\.com/detail/(?:[^/?#]+/)?|chrome\.google\.com/webstore/detail/(?:[^/?#]+/)?|microsoftedge\.microsoft\.com/addons/detail/(?:[^/?#]+/)?)([a-p]{32}).*)");
bool isStorePage(const std::string& url) { return std::regex_match(url, STORE); }

static std::string crxToZip(const std::string& b)
{
    if (b.size() < 16 || b.compare(0, 4, "Cr24")) return b;
    auto u32 = [&](size_t at) { return (uint32_t)(unsigned char)b[at] | ((uint32_t)(unsigned char)b[at + 1] << 8) | ((uint32_t)(unsigned char)b[at + 2] << 16) | ((uint32_t)(unsigned char)b[at + 3] << 24); };
    uint32_t v = u32(4);
    size_t start = v == 3 ? 12 + u32(8) : 16 + u32(8) + u32(12);
    return start < b.size() ? b.substr(start) : std::string();
}
static bool extract(const std::string& zip, const std::wstring& out)
{
    wchar_t tmp[MAX_PATH];
    GetTempPathW(MAX_PATH, tmp);
    std::wstring file = std::wstring(tmp) + L"qs-ext-" + std::to_wstring(GetTickCount64()) + L".zip";
    if (!writeText(file, zip)) return false;
    std::error_code ec;
    fs::remove_all(out, ec);
    fs::create_directories(out, ec);
    wchar_t sys[MAX_PATH];
    GetSystemDirectoryW(sys, MAX_PATH);
    std::wstring cmd = L"\"" + std::wstring(sys) + L"\\tar.exe\" -xf \"" + file + L"\" -C \"" + out + L"\"";
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi = {};
    bool ok = CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi);
    DWORD code = 1;
    if (ok) { WaitForSingleObject(pi.hProcess, 120000); GetExitCodeProcess(pi.hProcess, &code); CloseHandle(pi.hProcess); CloseHandle(pi.hThread); }
    DeleteFileW(file.c_str());
    return ok && code == 0 && fs::exists(fs::path(out) / L"manifest.json");
}
static std::vector<std::string> permissionLines(const json& m)
{
    std::vector<std::string> lines;
    bool all = false;
    std::set<std::string> hosts;
    std::vector<json> pats;
    for (auto k : { "permissions", "host_permissions" }) for (auto& p : m.value(k, json::array())) pats.push_back(p);
    for (auto& cs : m.value("content_scripts", json::array())) for (auto& p : cs.value("matches", json::array())) pats.push_back(p);
    for (auto& p : pats) {
        if (!p.is_string()) continue;
        std::string s = p.get<std::string>();
        if (s == "<all_urls>" || s.rfind("*://*/", 0) == 0 || s.rfind("http://*/", 0) == 0 || s.rfind("https://*/", 0) == 0) all = true;
        else if (s.find("://") != std::string::npos) { std::string h = s.substr(s.find("://") + 3); h = h.substr(0, h.find('/')); if (h.rfind("*.", 0) == 0) h = h.substr(2); hosts.insert(h); }
    }
    if (all) lines.push_back("Read and change all your data on all websites");
    else if (!hosts.empty()) { std::string l = "Read and change your data on "; int n = 0; for (auto& h : hosts) { if (n++ == 4) { l += " and " + std::to_string(hosts.size() - 4) + " more"; break; } l += (n > 1 ? ", " : "") + h; } lines.push_back(l); }
    static const std::map<std::string, std::string> text = { { "tabs", "Read your browsing history" }, { "history", "Read and change your browsing history" }, { "bookmarks", "Read and change your bookmarks" },
        { "cookies", "Read and change cookies" }, { "downloads", "Manage your downloads" }, { "notifications", "Display notifications" }, { "clipboardRead", "Read data you copy and paste" },
        { "clipboardWrite", "Modify data you copy and paste" }, { "geolocation", "Detect your physical location" } };
    for (auto& p : m.value("permissions", json::array()))
        if (p.is_string() && text.count(p.get<std::string>())) lines.push_back(text.at(p.get<std::string>()));
    return lines;
}
void addFromStore(Win* w, const std::string& url)
{
    std::smatch m;
    if (!std::regex_match(url, m, STORE)) return;
    std::string id = m[1];
    bool edge = url.find("microsoftedge") != std::string::npos;
    std::string src = edge ? "https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect&prodversion=140.0&x=id%3D" + id + "%26installsource%3Dondemand%26uc"
                           : "https://clients2.google.com/service/update2/crx?response=redirect&prodversion=140.0.0.0&acceptformat=crx2,crx3&x=id%3D" + id + "%26uc";
    int wid = w->id;
    inThread([src, id, wid] {
        auto r = httpGet(src, {}, 150u << 20);
        std::wstring tmp = extDir() + L"\\" + W(id) + L".new";
        bool ok = r.status == 200 && extract(crxToZip(r.body), tmp);
        onUI([r, ok, tmp, id, wid] {
            Win* w = nullptr;
            for (auto* x : app.wins) if (x->id == wid) w = x;
            HWND owner = w ? w->hwnd : nullptr;
            std::error_code ec;
            if (!ok) {
                fs::remove_all(tmp, ec);
                std::string why = r.error.empty() ? (r.status == 200 ? std::string("The download isn't an extension package.") : "The store answered " + std::to_string(r.status) + ".") : r.error;
                selftestNote("store-install", "failed: " + why);
                if (!app.selftest) MessageBoxW(owner, W("The extension couldn't be added. " + why).c_str(), L"Quicksilver", MB_OK | MB_ICONWARNING);
                return;
            }
            Ext* probe = load(tmp, true);
            std::string name = probe ? probe->name() : id;
            std::string body;
            for (auto& l : permissionLines(probe ? probe->raw : json::object())) body += "\n\u2022 " + l;
            delete probe;
            std::wstring q = W("Add \u201c" + name + "\u201d to Quicksilver?\n\n" + (body.empty() ? "It doesn't need any special permissions." : "It can:" + body));
            if (!app.selftest && MessageBoxW(owner, q.c_str(), L"Quicksilver", MB_OKCANCEL | MB_ICONQUESTION) != IDOK) { fs::remove_all(tmp, ec); return; }
            std::wstring dest = extDir() + L"\\" + W(id);
            if (g_exts.count(id)) stopBackground(g_exts[id]);
            fs::remove_all(dest, ec);
            fs::rename(tmp, dest, ec);
            if (ec) { MessageBoxW(owner, L"The extension couldn't be saved.", L"Quicksilver", MB_OK | MB_ICONWARNING); return; }
            if (Ext* e = load(dest, true)) { e->id = id; addExt(e, true); selftestNote("store-install", name); }
        });
    });
}

void setEnabled(const std::string& id, bool on)
{
    auto it = g_exts.find(id);
    if (it == g_exts.end()) return;
    Ext* e = it->second;
    if (e->enabled == on) return;
    e->enabled = on;
    if (!on) { for (auto* w : app.wins) if (g_popups.count(w) && g_popups[w].id == id) closePopup(w); stopBackground(e); }
    save();
    pushPlan();
    if (on) startBackground(e);
    app.refresh();
}
void remove(const std::string& id)
{
    auto it = g_exts.find(id);
    if (it == g_exts.end()) return;
    Ext* e = it->second;
    for (auto* w : app.wins) if (g_popups.count(w) && g_popups[w].id == id) closePopup(w);
    stopBackground(e);
    {
        std::lock_guard<std::mutex> l(g_serveMutex);
        g_exts.erase(it);
        closesocket(e->sock);
    }
    std::error_code ec;
    std::wstring base = extDir();
    if (e->path.size() > base.size() && e->path.compare(0, base.size(), base) == 0) fs::remove_all(e->path, ec);
    DeleteFileW(storageFile(id).c_str());
    DeleteFileW(dnrFile(id).c_str());
    delete e;
    save();
    pushPlan();
    app.refresh();
}

void init()
{
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    g_api = readText(appDir() + L"\\ext\\api.js");
    WNDCLASSEXW wc = { sizeof(wc) };
    wc.lpfnWndProc = DefWindowProcW;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"QuicksilverHidden";
    RegisterClassExW(&wc);
    g_hidden = CreateWindowExW(WS_EX_TOOLWINDOW, L"QuicksilverHidden", L"", WS_POPUP, -32000, -32000, 10, 10, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
    json reg = registry();
    if (reg.empty()) {
        // extensions added in the Electron builds (2.x)
        PWSTR p = nullptr;
        if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_RoamingAppData, 0, nullptr, &p))) {
            json old = json::parse(readText(std::wstring(p) + L"\\Quicksilver\\prefs.json"), nullptr, false);
            if (old.is_object())
                for (auto& x : old.value("extensions", json::array()))
                    if (x.is_object() && x.contains("path")) { std::wstring f = W(x.value("path", "")); if (Ext* e = load(f, x.value("enabled", true))) reg[e->id] = { { "path", U(f) }, { "enabled", e->enabled } }, delete e; }
        }
        CoTaskMemFree(p);
    }
    for (auto& [id, v] : reg.items()) {
        Ext* e = load(W(v.value("path", "")), v.value("enabled", true));
        if (!e) continue;
        int preferred = v.value("port", 0);
        if (!preferred) { unsigned h = 0; for (char c : e->id) h = h * 31 + c; preferred = 30000 + (int)(h % 30000); }
        if (!listenOn(e, preferred)) { delete e; continue; }
        g_exts[e->id] = e;
    }
    save();
    std::thread(serveLoop).detach();
    // backgrounds start once WebKit's context exists
    onUI([] { for (auto& [id, e] : g_exts) startBackground(e); });
}

}
