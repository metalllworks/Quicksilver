// Loaded by WebKit into every web process. Runs extension content scripts in one isolated world per extension,
// gives extension pages and those worlds window.webkit.messageHandlers (qsext, qsstore), and carries their calls
// to Quicksilver and the answers back. Quicksilver sends the list of extensions as the "plan". Also blocks requests:
// Quicksilver's tracker list and extensions' declarativeNetRequest block and allow rules (see dnr.h).
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <WebKit/WKBase.h>
#include <WebKit/WKString.h>
#include <WebKit/WKType.h>
#include <WebKit/WKURL.h>
#include <WebKit/WKBundle.h>
#include <WebKit/WKBundlePrivate.h>
#include <WebKit/WKBundlePage.h>
#include <WebKit/WKBundleFrame.h>
#include <WebKit/WKBundleScriptWorld.h>
#include <WebKit/WKBundlePageLoaderClient.h>
#include <WebKit/WKBundlePageResourceLoadClient.h>
#include <WebKit/WKURLRequest.h>
#include <JavaScriptCore/JavaScript.h>
#include <fstream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include "json.hpp"
#include "match.h"
#include "dnr.h"

using json = nlohmann::json;

static WKBundleRef g_bundle;
static json g_plan = json::object();
static std::map<std::string, WKBundleScriptWorldRef> g_worlds;     // extension id -> its world
static std::map<uint64_t, WKBundleFrameRef> g_frames;              // our ids for frames that have a bridge
static std::map<WKBundleFrameRef, uint64_t> g_frameIds;
static std::map<WKBundleFrameRef, std::set<std::string>> g_done;   // per document: "<ext>|<index>" already injected
static uint64_t g_nextFrame = 1;
enum class Mode { Normal, Private, Tor };
static std::map<WKBundlePageRef, Mode> g_modes;                     // from the page group Quicksilver gave the page
static std::vector<std::string> g_trackers;                         // hosts blocked when loaded by another site
static std::map<std::string, std::unique_ptr<qsdnr::Ruleset>> g_rules;   // extension id -> its rules
static bool g_rulesStale = true;
static std::map<WKBundleFrameRef, std::set<std::string>> g_allowAll;    // frames an extension's allowAllRequests rule covers

static std::string str(WKStringRef s)
{
    if (!s) return {};
    size_t n = WKStringGetMaximumUTF8CStringSize(s);
    std::string out(n, '\0');
    out.resize(WKStringGetUTF8CString(s, out.data(), n) ? strlen(out.c_str()) : 0);
    return out;
}
static std::string str(WKURLRef u)
{
    if (!u) return {};
    WKStringRef s = WKURLCopyString(u);
    std::string out = str(s);
    WKRelease(s);
    return out;
}
static std::string frameURL(WKBundleFrameRef f)
{
    WKURLRef u = WKBundleFrameCopyURL(f);
    std::string s = str(u);
    if (u) WKRelease(u);
    return s;
}
static std::string readFile(const std::string& utf8path)
{
    int n = MultiByteToWideChar(CP_UTF8, 0, utf8path.c_str(), -1, nullptr, 0);
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, utf8path.c_str(), -1, w.data(), n);
    std::ifstream f(w.c_str(), std::ios::binary);
    std::stringstream ss;
    ss << f.rdbuf();
    std::string s = ss.str();
    if (s.size() >= 3 && (unsigned char)s[0] == 0xEF && (unsigned char)s[1] == 0xBB && (unsigned char)s[2] == 0xBF) s.erase(0, 3);
    return s;
}

static uint64_t frameId(WKBundleFrameRef f)
{
    auto it = g_frameIds.find(f);
    if (it != g_frameIds.end()) return it->second;
    uint64_t id = g_nextFrame++;
    g_frameIds[f] = id;
    g_frames[id] = f;
    return id;
}
static void forgetFrame(WKBundleFrameRef f)
{
    auto it = g_frameIds.find(f);
    if (it != g_frameIds.end()) { g_frames.erase(it->second); g_frameIds.erase(it); }
    g_done.erase(f);
}

static WKBundleScriptWorldRef worldFor(const std::string& ext)
{
    if (ext.empty()) return WKBundleScriptWorldNormalWorld();
    auto it = g_worlds.find(ext);
    if (it != g_worlds.end()) return it->second;
    WKBundleScriptWorldRef w = WKBundleScriptWorldCreateWorld();
    g_worlds[ext] = w;
    return w;
}

static void post(WKBundlePageRef page, const json& j)
{
    WKStringRef name = WKStringCreateWithUTF8CString("qs");
    WKStringRef body = WKStringCreateWithUTF8CString(j.dump().c_str());
    WKBundlePagePostMessage(page, name, body);
    WKRelease(name);
    WKRelease(body);
}

static void run(JSGlobalContextRef ctx, const std::string& code, const std::string& source)
{
    JSStringRef s = JSStringCreateWithUTF8CString(code.c_str());
    JSStringRef u = JSStringCreateWithUTF8CString(source.c_str());
    JSValueRef exc = nullptr;
    JSEvaluateScript(ctx, s, nullptr, u, 1, &exc);
    if (exc) WKBundleReportException(ctx, exc);
    JSStringRelease(s);
    JSStringRelease(u);
}

// The world a bridge was made for travels in the closure of the function below, so a page can't claim another.
static JSValueRef native(JSContextRef ctx, JSObjectRef, JSObjectRef, size_t argc, const JSValueRef argv[], JSValueRef*)
{
    if (argc < 1 || !JSValueIsString(ctx, argv[0])) return JSValueMakeUndefined(ctx);
    JSStringRef s = JSValueToStringCopy(ctx, argv[0], nullptr);
    size_t n = JSStringGetMaximumUTF8CStringSize(s);
    std::string text(n, '\0');
    text.resize(JSStringGetUTF8CString(s, text.data(), n) - 1);
    JSStringRelease(s);
    WKBundleFrameRef f = WKBundleFrameForJavaScriptContext(ctx);
    if (!f) return JSValueMakeUndefined(ctx);
    json j = json::parse(text, nullptr, false);
    if (j.is_discarded() || !j.is_object()) return JSValueMakeUndefined(ctx);
    j["f"] = frameId(f);
    j["url"] = frameURL(f);
    j["main"] = WKBundleFrameIsMainFrame(f);
    post(WKBundleFrameGetPage(f), j);
    return JSValueMakeUndefined(ctx);
}

static void bridge(WKBundleFrameRef f, const std::string& ext)
{
    JSGlobalContextRef ctx = WKBundleFrameGetJavaScriptContextForWorld(f, worldFor(ext));
    if (!ctx) return;
    frameId(f);
    JSObjectRef global = JSContextGetGlobalObject(ctx);
    JSStringRef name = JSStringCreateWithUTF8CString("__qsNative");
    JSObjectSetProperty(ctx, global, name, JSObjectMakeFunctionWithCallback(ctx, name, native), kJSPropertyAttributeDontEnum, nullptr);
    JSStringRelease(name);
    std::string w = json(ext).dump();
    run(ctx, R"JS((() => {
  const native = globalThis.__qsNative; delete globalThis.__qsNative;
  if (globalThis.__qsb || !native) return;
  let n = 0; const cbs = new Map();
  const post = (h, msg) => new Promise((res, rej) => { const cb = ++n; cbs.set(cb, [res, rej]); native(JSON.stringify({ k: "call", h, cb, w: )JS" + w + R"JS(, msg })); });
  Object.defineProperty(globalThis, "__qsb", { value: Object.freeze({
    done(cb, v, e) { const c = cbs.get(cb); if (!c) return; cbs.delete(cb); if (e) c[1](new Error(e)); else c[0](v); },
    async run(id, fn) { let v = null, e = null; try { v = await fn(); } catch (x) { e = String((x && x.message) || x); }
      let s; try { s = JSON.stringify(v === undefined ? null : v); } catch (x) { s = "null"; }
      native(JSON.stringify({ k: "done", id, v: s, e, w: )JS" + w + R"JS( })); },
  }) });
  const handlers = Object.freeze({ qsext: Object.freeze({ postMessage: m => post("qsext", m) }), qsstore: Object.freeze({ postMessage: m => post("qsstore", m) }) });
  try { Object.defineProperty(globalThis, "webkit", { value: Object.freeze({ messageHandlers: handlers }), configurable: false }); } catch (e) {}
})();)JS", "quicksilver://bridge");
}

static std::string originOf(const std::string& url)
{
    size_t p = url.find("://");
    if (p == std::string::npos) return {};
    size_t e = url.find('/', p + 3);
    return url.substr(0, e == std::string::npos ? url.size() : e);
}

// Extension pages (popups, options, background) live at http://127.0.0.1:<port>/ with one port per extension.
static std::string extForOrigin(const std::string& origin)
{
    for (auto& e : g_plan.value("exts", json::array()))
        if (e.value("origin", "") == origin) return e.value("id", "");
    return {};
}

static void inject(WKBundleFrameRef f, bool start)
{
    std::string url = frameURL(f);
    if (url.rfind("http://", 0) && url.rfind("https://", 0)) return;
    if (!extForOrigin(originOf(url)).empty()) return;
    bool main = WKBundleFrameIsMainFrame(f);
    for (auto& e : g_plan.value("exts", json::array())) {
        std::string id = e.value("id", "");
        auto& scripts = e["scripts"];
        for (size_t i = 0; i < scripts.size(); i++) {
            auto& cs = scripts[i];
            if (cs.value("start", false) != start || (!main && !cs.value("all", false))) continue;
            if (!qsmatch::any(cs.value("matches", json::array()), url) || qsmatch::any(cs.value("exclude", json::array()), url)) continue;
            std::string key = id + "|" + std::to_string(i);
            if (!g_done[f].insert(key).second) continue;
            bool mainWorld = cs.value("main", false);
            std::string world = mainWorld ? "" : id;
            JSGlobalContextRef ctx = WKBundleFrameGetJavaScriptContextForWorld(f, worldFor(world));
            if (!ctx) continue;
            if (!mainWorld && g_done[f].insert(id + "|shim").second) {
                bridge(f, id);
                run(ctx, e.value("shim", ""), "chrome-extension://" + id + "/__qs/api.js");
            }
            for (auto& css : cs.value("css", json::array())) {
                std::string code = "(() => { const s = document.createElement('style'); s.textContent = " + json(readFile(css.get<std::string>())).dump() +
                    "; const put = () => (document.head || document.documentElement).append(s); if (document.documentElement) put(); else new MutationObserver((m, o) => { if (document.documentElement) { o.disconnect(); put(); } }).observe(document, { childList: true }); })();";
                run(ctx, code, "chrome-extension://" + id + "/style");
            }
            for (auto& js : cs.value("js", json::array())) {
                std::string path = js.value("path", "");
                run(ctx, "try {\n" + readFile(path) + "\n} catch (e) { console.error(e); }", js.value("url", ""));
            }
        }
    }
}

static void didClearWindowObject(WKBundlePageRef, WKBundleFrameRef f, WKBundleScriptWorldRef world, const void*)
{
    if (world != WKBundleScriptWorldNormalWorld()) return;
    g_done.erase(f);
    std::string url = frameURL(f);
    std::string ext = extForOrigin(originOf(url));
    if (!ext.empty()) {
        WKBundleFrameRef top = WKBundlePageGetMainFrame(WKBundleFrameGetPage(f));
        if (top == f || (top && extForOrigin(originOf(frameURL(top))) == ext)) bridge(f, "");
        return;
    }
    inject(f, true);
}
static void didFinishDocumentLoad(WKBundlePageRef, WKBundleFrameRef f, WKTypeRef*, const void*) { inject(f, false); }
static void didRemoveFrame(WKBundlePageRef, WKBundleFrameRef f, WKTypeRef*, const void*) { forgetFrame(f); g_allowAll.erase(f); }

static void evalIn(WKBundlePageRef page, const json& j)
{
    std::string k = j.value("k", "");
    std::string world = j.value("w", "");
    WKBundleFrameRef f = nullptr;
    if (j.contains("f")) {
        auto it = g_frames.find(j["f"].get<uint64_t>());
        if (it != g_frames.end()) f = it->second;
    } else
        f = WKBundlePageGetMainFrame(page);
    if (k == "reply") {
        if (!f) return;
        JSGlobalContextRef ctx = WKBundleFrameGetJavaScriptContextForWorld(f, worldFor(world));
        if (!ctx) return;
        run(ctx, "globalThis.__qsb && __qsb.done(" + j.value("cb", json(0)).dump() + ", " + j.value("v", "null") + ", " + j.value("e", json(nullptr)).dump() + ");", "quicksilver://reply");
    } else if (k == "eval") {
        json fail = { { "k", "done" }, { "id", j.value("id", 0) }, { "v", "null" }, { "e", "Could not establish connection. Receiving end does not exist." } };
        if (!f || (world.empty() && extForOrigin(originOf(frameURL(f))).empty())) return post(page, fail);
        JSGlobalContextRef ctx = WKBundleFrameGetJavaScriptContextForWorld(f, worldFor(world));
        if (!ctx) return post(page, fail);
        bridge(f, world);
        run(ctx, "__qsb.run(" + j.value("id", json(0)).dump() + ", async () => {\n" + j.value("code", "") + "\n});", "quicksilver://eval");
    }
}

static void setPlan(WKTypeRef body)
{
    if (!body || WKGetTypeID(body) != WKStringGetTypeID()) return;
    json p = json::parse(str((WKStringRef)body), nullptr, false);
    if (p.is_discarded()) return;
    g_plan = p;
    g_rulesStale = true;
}

static void loadRules()
{
    g_rulesStale = false;
    g_trackers.clear();
    for (auto& h : g_plan.value("trackers", json::array())) if (h.is_string()) g_trackers.push_back(qsdnr::lower(h.get<std::string>()));
    g_rules.clear();
    for (auto& e : g_plan.value("exts", json::array())) {
        json d = e.value("dnr", json::object());
        auto rs = std::make_unique<qsdnr::Ruleset>();
        for (auto& f : d.value("files", json::array()))
            if (f.is_string()) rs->addAll(json::parse(readFile(f.get<std::string>()), nullptr, false));
        rs->addAll(d.value("rules", json::array()));
        if (!rs->empty()) g_rules[e.value("id", "")] = std::move(rs);
    }
}

// Returning no request cancels it.
static WKURLRequestRef willSendRequest(WKBundlePageRef page, WKBundleFrameRef frame, uint64_t, WKURLRequestRef request, WKURLResponseRef, const void*)
{
    auto keep = [&] { WKRetain(request); return request; };
    auto m = g_modes.find(page);
    Mode mode = m == g_modes.end() ? Mode::Normal : m->second;
    if (mode == Mode::Tor) return keep();
    WKURLRef u = WKURLRequestCopyURL(request);
    qsdnr::Request q;
    q.url = qsdnr::parse(str(u));
    if (u) WKRelease(u);
    if (!q.url.ok || (q.url.scheme != "http" && q.url.scheme != "https" && q.url.scheme != "ws" && q.url.scheme != "wss")) return keep();
    if (g_rulesStale) loadRules();
    q.lowerUrl = qsdnr::lower(q.url.full);
    WKURLRef pu = WKBundleFrameCopyProvisionalURL(frame);
    std::string provisional = str(pu);
    if (pu) WKRelease(pu);
    bool main = WKBundleFrameIsMainFrame(frame);
    WKBundleFrameRef top = WKBundlePageGetMainFrame(page);
    if (!provisional.empty() && provisional == q.url.full) {
        q.frame = main ? 1 : 2;
        if (!main && top) q.initiator = qsdnr::parse(frameURL(top));
    } else {
        q.initiator = qsdnr::parse(frameURL(frame));
        if (!q.initiator.ok && top) q.initiator = qsdnr::parse(frameURL(top));
    }
    if (!extForOrigin(originOf(q.initiator.full)).empty()) return keep();
    q.thirdParty = q.initiator.ok && qsdnr::site(q.url.host) != qsdnr::site(q.initiator.host);
    if (q.frame == 0 && q.thirdParty && qsdnr::anyDomain(q.url.host, g_trackers)) return nullptr;
    if (mode == Mode::Private) return keep();
    if (q.frame) g_allowAll[frame].clear();
    auto covered = g_allowAll.find(frame);
    for (auto& [id, rs] : g_rules) {
        if (q.frame == 0 && covered != g_allowAll.end() && covered->second.count(id)) continue;
        qsdnr::Act a = rs->decide(q);
        if (a == qsdnr::Act::AllowAll) g_allowAll[frame].insert(id);
        if (a == qsdnr::Act::Block) return nullptr;
    }
    return keep();
}

static void didCreatePage(WKBundleRef, WKBundlePageRef page, const void*)
{
    WKStringRef group = WKBundlePageCopyGroupIdentifier(page);
    std::string g = str(group);
    if (group) WKRelease(group);
    g_modes[page] = g == "qs-tor" ? Mode::Tor : g == "qs-private" ? Mode::Private : Mode::Normal;
    WKBundlePageResourceLoadClientV0 r = {};
    r.base.version = 0;
    r.willSendRequestForFrame = willSendRequest;
    WKBundlePageSetResourceLoadClient(page, &r.base);
    WKBundlePageLoaderClientV0 c = {};
    c.base.version = 0;
    c.didClearWindowObjectForFrame = didClearWindowObject;
    c.didFinishDocumentLoadForFrame = didFinishDocumentLoad;
    c.didRemoveFrameFromHierarchy = didRemoveFrame;
    WKBundlePageSetPageLoaderClient(page, &c.base);
}
static void willDestroyPage(WKBundleRef, WKBundlePageRef page, const void*) { g_modes.erase(page); }
static void didReceiveMessage(WKBundleRef, WKStringRef name, WKTypeRef body, const void*)
{
    if (str(name) == "plan") setPlan(body);
}
static void didReceiveMessageToPage(WKBundleRef, WKBundlePageRef page, WKStringRef name, WKTypeRef body, const void*)
{
    if (str(name) != "qs" || !body || WKGetTypeID(body) != WKStringGetTypeID()) return;
    json j = json::parse(str((WKStringRef)body), nullptr, false);
    if (!j.is_discarded()) evalIn(page, j);
}

extern "C" __declspec(dllexport) void WKBundleInitialize(WKBundleRef bundle, WKTypeRef initializationUserData)
{
    g_bundle = bundle;
    setPlan(initializationUserData);
    WKBundleClientV1 c = {};
    c.base.version = 1;
    c.didCreatePage = didCreatePage;
    c.willDestroyPage = willDestroyPage;
    c.didReceiveMessage = didReceiveMessage;
    c.didReceiveMessageToPage = didReceiveMessageToPage;
    WKBundleSetClient(bundle, &c.base);
}
