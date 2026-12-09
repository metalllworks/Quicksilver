// --selftest <folder>: drives the real app through its main features and writes results.json plus screenshots there.
// Used by CI on a Windows runner. The test extension's folder comes from QS_TEST_EXT.
#include "qs.h"
#include <atomic>
#include <mutex>
#include <thread>

static std::mutex g_mutex;
static json g_results = json::object();
static std::atomic<bool> g_written { false };
static std::map<UINT_PTR, std::function<void()>> g_timers;

static void put(const std::string& key, const json& v)
{
    std::lock_guard<std::mutex> l(g_mutex);
    g_results[key] = v;
}

void selftestNote(const std::string& key, const json& value)
{
    if (!app.selftest) return;
    std::lock_guard<std::mutex> l(g_mutex);
    g_results["notes"][key] = value;
}

static void write()
{
    std::lock_guard<std::mutex> l(g_mutex);
    CreateDirectoryW(app.selftestOut.c_str(), nullptr);
    writeText(app.selftestOut + L"\\results.json", g_results.dump(2));
}

static void after(int ms, std::function<void()> fn)
{
    UINT_PTR id = SetTimer(nullptr, 0, ms, [](HWND, UINT, UINT_PTR id, DWORD) {
        KillTimer(nullptr, id);
        auto it = g_timers.find(id);
        if (it == g_timers.end()) return;
        auto f = it->second;
        g_timers.erase(it);
        f();
    });
    g_timers[id] = fn;
}

// Polls a condition every 250 ms until it holds or the time runs out.
static void waitFor(std::function<bool()> cond, int ms, std::function<void(bool)> then)
{
    if (cond()) return then(true);
    if (ms <= 0) return then(false);
    after(250, [=] { waitFor(cond, ms - 250, then); });
}

static void eval(WKPageRef page, const std::string& expr, std::function<void(json)> then)
{
    auto* fn = new std::function<void(json)>(then);
    WKStringRef s = WKS("JSON.stringify((() => { try { return " + expr + "; } catch (e) { return 'error: ' + e.message; } })())");
    WKPageEvaluateJavaScriptInMainFrame(page, s, fn, [](WKTypeRef r, WKErrorRef err, void* ctx) {
        auto* fn = (std::function<void(json)>*)ctx;
        json v;
        std::string text;
        if (scriptResult(r, text)) v = json::parse(text, nullptr, false);
        else if (r) v = "unreadable result, type " + std::to_string(WKGetTypeID(r));
        else if (err) { WKStringRef d = WKErrorCopyLocalizedDescription(err); v = "error: " + S(d); if (d) WKRelease(d); }
        else v = "no result and no error";
        (*fn)(v.is_discarded() ? json() : v);
        delete fn;
    });
    WKRelease(s);
}

static void shot(Win* w, const std::string& name)
{
    if (!w) return;
    SetForegroundWindow(w->hwnd);
    std::string png = capturePNG(w->hwnd);
    if (!png.empty()) writeText(app.selftestOut + L"\\" + W(name) + L".png", png);
}

static void load(Tab* t, const std::string& url)
{
    t->loading = true;
    WKURLRef u = WKU(url);
    WKPageLoadURL(t->page, u);
    WKRelease(u);
}

static void finish()
{
    if (g_written.exchange(true)) return;
    put("finished", true);
    write();
    PostQuitMessage(0);
}

using Step = std::function<void(std::function<void()>)>;
static void chain(std::vector<Step> steps, size_t i = 0)
{
    if (i >= steps.size()) return finish();
    write();
    steps[i]([steps, i] { chain(steps, i + 1); });
}

void selftestStart()
{
    put("version", versionString());
    std::thread([] {
        Sleep(12 * 60 * 1000);
        if (g_written.exchange(true)) return;
        put("finished", false);
        put("timeout", true);
        write();
        ExitProcess(3);
    }).detach();

    Win* w = app.wins.front();
    MoveWindow(w->hwnd, 0, 0, 1280, 860, TRUE);
    std::vector<Step> steps;

    steps.push_back([w](auto next) {
        Tab* t = w->cur;
        load(t, "https://example.com/");
        waitFor([t] { return !t->loading; }, 30000, [=](bool ok) {
            put("exampleLoaded", ok);
            put("exampleURL", t->url());
            eval(t->page, "[document.title, location.href, document.querySelector('h1') && document.querySelector('h1').textContent]", [=](json v) {
                put("example", v);
                shot(w, "1-example");
                next();
            });
        });
    });

    steps.push_back([w](auto next) {
        Tab* t = w->cur;
        WKStringRef s = WKS("const r = {}; for (const u of ['https://www.google-analytics.com/analytics.js', 'https://www.iana.org/favicon.ico']) {"
                            " try { await fetch(u, { mode: 'no-cors', cache: 'no-store' }); r[u] = 'loaded'; } catch (e) { r[u] = 'blocked'; } } return JSON.stringify(r);");
        WKMutableDictionaryRef args = WKMutableDictionaryCreate();
        auto* fn = new std::function<void()>(next);
        WKPageCallAsyncJavaScript(t->page, s, args, nullptr, fn, [](WKTypeRef r, WKErrorRef, void* ctx) {
            auto* fn = (std::function<void()>*)ctx;
            std::string text;
            put("blocker", scriptResult(r, text) ? json::parse(text, nullptr, false) : json(r ? "unreadable result, type " + std::to_string(WKGetTypeID(r)) : std::string("no result")));
            (*fn)();
            delete fn;
        });
        WKRelease(s);
        WKRelease(args);
    });

    wchar_t extPath[MAX_PATH] = {};
    if (GetEnvironmentVariableW(L"QS_TEST_EXT", extPath, MAX_PATH)) {
        std::wstring folder = extPath;
        steps.push_back([w, folder](auto next) {
            ext::install(folder);
            json l = ext::list(w);
            put("extInstalled", l);
            std::string id;
            for (auto& e : l) if (e.value("name", "") == "Quicksilver Test") id = e.value("id", "");
            if (id.empty()) return next();
            put("extId", id);
            Tab* t = w->cur;
            load(t, "https://example.com/?ext");
            waitFor([t] { return !t->loading; }, 30000, [=](bool) {
                after(3000, [=] {
                    eval(t->page, "({ attr: document.documentElement.dataset.qsTest || null, reply: document.documentElement.dataset.qsReply || null,"
                                  " stored: document.documentElement.dataset.qsStored || null, probe: document.documentElement.dataset.qsProbe || null, leaked: typeof window.__qsTestIsolated !== 'undefined',"
                                  " chromeInPage: typeof chrome !== 'undefined' && !!(chrome.runtime && chrome.runtime.id) })", [=](json v) {
                        put("extContent", v);
                        shot(w, "2-extension-content");
                        ext::click(w, id, json::object());
                        after(3000, [=] {
                            shot(w, "3-extension-popup");
                            put("extPopupOpen", ext::closePopup(w));
                            next();
                        });
                    });
                });
            });
        });
    }

    steps.push_back([w](auto next) {
        ext::addFromStore(w, "https://chromewebstore.google.com/detail/ddkjiahejlhfcafbddmgiahcphecmpfh");
        waitFor([w] { for (auto& e : ext::list(w)) if (e.value("id", "") == "ddkjiahejlhfcafbddmgiahcphecmpfh") return true; return false; }, 90000, [=](bool ok) {
            put("storeInstall", ok);
            if (!ok) return next();
            Tab* t = w->cur;
            load(t, "https://example.com/?store");
            waitFor([t] { return !t->loading; }, 30000, [=](bool) { after(2000, [=] { shot(w, "4-store-extension"); next(); }); });
        });
    });

    steps.push_back([w](auto next) {
        Tab* t = w->cur;
        load(t, "https://check.torproject.org/api/ip");
        waitFor([t] { return !t->loading; }, 30000, [=](bool) {
            eval(t->page, "document.body ? document.body.innerText : null", [=](json v) {
                json body = v.is_string() ? json::parse(v.get<std::string>(), nullptr, false) : json();
                put("normalWindowCheck", body.is_discarded() ? v : body);
                next();
            });
        });
    });

    wchar_t only[16] = {};
    if (GetEnvironmentVariableW(L"QS_TEST_ONLY", only, 16) && std::wstring(only) == L"tor") steps.clear();
    steps.push_back([](auto next) {
        put("torProxy", tor::proxyKind());
        tor::start();
        Win* tw = new Win(true, true);
        MoveWindow(tw->hwnd, 40, 40, 1280, 860, TRUE);
        Tab* t = tw->newTab("https://check.torproject.org/api/ip");
        waitFor([] { return tor::ready(); }, 240000, [=](bool ready) {
            put("torReady", ready);
            put("torStatus", tor::status());
            if (!ready) { shot(tw, "5-tor"); return next(); }
            waitFor([t] { return !t->loading && t->url().find("torproject") != std::string::npos; }, 60000, [=](bool) {
                after(1500, [=] {
                    eval(t->page, "document.body ? document.body.innerText : null", [=](json v) {
                        json body = v.is_string() ? json::parse(v.get<std::string>(), nullptr, false) : json();
                        put("torCheck", body.is_discarded() ? v : body);
                        load(t, "https://check.torproject.org/");
                        waitFor([t] { return !t->loading; }, 60000, [=](bool) { after(1500, [=] { shot(tw, "5-tor"); next(); }); });
                    });
                });
            });
        });
    });

    // Last, since probing codecs can take the web process down on systems without Media Foundation.
    steps.push_back([w](auto next) {
        eval(w->cur->page, R"(({
            mse: typeof MediaSource !== 'undefined',
            mseH264: typeof MediaSource !== 'undefined' && MediaSource.isTypeSupported('video/mp4; codecs="avc1.42E01E, mp4a.40.2"'),
            mseVp9: typeof MediaSource !== 'undefined' && MediaSource.isTypeSupported('video/webm; codecs="vp9"'),
            mp4: document.createElement('video').canPlayType('video/mp4; codecs="avc1.42E01E"'),
            webm: document.createElement('video').canPlayType('video/webm; codecs="vp9"'),
            webgl: !!document.createElement('canvas').getContext('webgl'),
            webgl2: !!document.createElement('canvas').getContext('webgl2'),
            rtc: typeof RTCPeerConnection !== 'undefined',
            wasm: typeof WebAssembly === 'object',
            ua: navigator.userAgent
        }))", [=](json v) { put("capabilities", v); next(); });
    });

    after(1500, [steps] { chain(steps); });
}
