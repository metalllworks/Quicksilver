// Quicksilver for Windows on WebKit (WinCairo). Shared declarations.
#pragma once
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <WebKit/WKBase.h>
#include <WebKit/WebKit2_C.h>
#include <WebKit/WKView.h>
#include <WebKit/WKContextConfigurationRef.h>
#include <WebKit/WKPageConfigurationRef.h>
#include <WebKit/WKPageUIClient.h>
#include <WebKit/WKPageNavigationClient.h>
#include <WebKit/WKPageStateClient.h>
#include <WebKit/WKPageInjectedBundleClient.h>
#include <WebKit/WKUserContentControllerRef.h>
#include <WebKit/WKUserContentExtensionStoreRef.h>
#include <WebKit/WKUserScriptRef.h>
#include <WebKit/WKScriptMessageRef.h>
#include <WebKit/WKWebsiteDataStoreRef.h>
#include <WebKit/WKWebsiteDataStoreConfigurationRef.h>
#include <WebKit/WKWebsiteDataStoreRefCurl.h>
#include <WebKit/WKPreferencesRef.h>
#include <WebKit/WKPreferencesRefPrivate.h>
#include <WebKit/WKDownloadRef.h>
#include <WebKit/WKDownloadClient.h>
#include <WebKit/WKNavigationActionRef.h>
#include <WebKit/WKNavigationResponseRef.h>
#include <WebKit/WKFramePolicyListener.h>
#include <WebKit/WKFrameInfoRef.h>
#include <WebKit/WKOpenPanelResultListener.h>
#include <WebKit/WKOpenPanelParametersRef.h>
#include <WebKit/WKPageFullScreenClient.h>
#include <WebKit/WKInspector.h>
#include <WebKit/WKPagePrivate.h>
#include <commdlg.h>
#include <shlobj.h>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>
#include "json.hpp"

using json = nlohmann::json;

// ---- strings and WebKit values
std::wstring W(const std::string& utf8);
std::string U(const std::wstring& wide);
std::string S(WKStringRef s);
std::string S(WKURLRef u);
// The value a page script returned: a string as it is, anything else as JSON. False when there was none.
bool scriptResult(WKTypeRef r, std::string& out);
WKStringRef WKS(const std::string& s);   // caller releases
WKURLRef WKU(const std::string& s);      // caller releases

// ---- files and places
std::wstring appDir();
std::wstring dataDir();
std::string readText(const std::wstring& path);
bool writeText(const std::wstring& path, const std::string& data);
std::wstring downloadsDir();
std::string fileURL(const std::wstring& path);

// ---- network and crypto, synchronous (call off the UI thread)
struct HttpResult { int status = 0; std::string body; std::string error; };
HttpResult httpGet(const std::string& url, const std::vector<std::wstring>& headers = {}, size_t limit = 400u << 20);
// Any method, http or https. Redirects are followed only to addresses `allow` accepts.
struct HttpResponse {
    int status = 0;
    std::string statusText, url, body, error;
    std::vector<std::pair<std::string, std::string>> headers;
};
HttpResponse httpRequest(const std::string& method, const std::string& url, const std::vector<std::pair<std::string, std::string>>& headers,
    const std::string& body, size_t limit, std::function<bool(const std::string&)> allow);
std::string sha256hex(const std::string& data);
std::string base64(const std::string& data);

// ---- run on the UI thread from a worker
void onUI(std::function<void()> fn);
void inThread(std::function<void()> fn);

// ---- pictures of windows
std::string capturePNG(HWND hwnd, RECT* screenRect = nullptr);   // PNG bytes of what's on screen there

// ---- browser objects
struct Win;
struct Tab {
    Win* win = nullptr;
    WKViewRef view = nullptr;
    WKPageRef page = nullptr;
    std::string favicon;
    bool loading = false;
    int id = 0;
    std::string pendingURL;
    HWND hwnd() const { return WKViewGetWindow(view); }
    std::string url() const;
    std::string title() const;
};

struct Win {
    HWND hwnd = nullptr;
    WKViewRef chrome = nullptr;
    std::vector<Tab*> tabs;
    Tab* cur = nullptr;
    bool priv = false, tor = false;
    int menus = 0;
    int id = 0;
    WKPageConfigurationRef pageConf = nullptr;
    Win(bool isPrivate, bool viaTor);
    Tab* newTab(const std::string& url, bool focus = true, WKPageConfigurationRef conf = nullptr);
    void select(Tab* t);
    void close(Tab* t);
    void layout();
    void sync();
    void overlay(bool on);
    void emit(const std::string& channel, const json& data);
    double scale() const;
    RECT pageRect() const;
};

struct App {
    WKContextRef context = nullptr;
    WKWebsiteDataStoreRef store = nullptr;
    json prefs = json::object();
    std::vector<Win*> wins;
    Win* last = nullptr;
    std::string newtab;
    bool selftest = false;
    std::wstring selftestOut;
    void savePrefs();
    Win* focused();
    Tab* tabById(int id);
    std::vector<Tab*> allTabs(bool includePrivate = false);
    void refresh();
};
extern App app;

std::string toUrl(const std::string& text);
bool handleKey(Win* w, UINT msg, WPARAM wp);
void checkUpdates(bool manual);
std::string versionString();

// ---- extensions (ext.cpp)
namespace ext {
void init();
json list(Win* w);
std::string note();
void click(Win* w, const std::string& id, const json& rect);
bool closePopup(Win* w);
void tabEvent(const char* kind, Tab* t, const json& extra = json::object());
void setEnabled(const std::string& id, bool on);
void remove(const std::string& id);
void addFolder(Win* w);
void addFromStore(Win* w, const std::string& url);
bool isStorePage(const std::string& url);
void fromBundle(WKPageRef page, const json& msg);
void pageGone(WKPageRef page);
WKTypeRef bundleInitData();
void install(const std::wstring& folder, bool enabled = true);
}

// ---- Tor (tor.cpp)
namespace tor {
void start();
bool ready();
std::string status();
int port();
std::string proxyKind();
std::string proxyURL();
void stop();
}

// ---- self-test (selftest.cpp)
void selftestStart();
void selftestNote(const std::string& key, const json& value);
