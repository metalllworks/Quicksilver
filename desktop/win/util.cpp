#include "qs.h"
#include <bcrypt.h>
#include <JavaScriptCore/JavaScript.h>
#include <WebKit/WKNumber.h>
#include <WebKit/WKSerializedScriptValue.h>
#include <shlobj.h>
#include <wincodec.h>
#include <winhttp.h>
#include <fstream>
#include <mutex>
#include <sstream>
#include <thread>

std::wstring W(const std::string& s)
{
    if (s.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), w.data(), n);
    return w;
}
std::string U(const std::wstring& w)
{
    if (w.empty()) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    std::string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), s.data(), n, nullptr, nullptr);
    return s;
}
std::string S(WKStringRef s)
{
    if (!s) return {};
    size_t n = WKStringGetMaximumUTF8CStringSize(s);
    std::string out(n, '\0');
    size_t got = WKStringGetUTF8CString(s, out.data(), n);
    out.resize(got ? got - 1 : 0);
    return out;
}
std::string S(WKURLRef u)
{
    if (!u) return {};
    WKStringRef s = WKURLCopyString(u);
    std::string out = S(s);
    WKRelease(s);
    return out;
}
WKStringRef WKS(const std::string& s) { return WKStringCreateWithUTF8CString(s.c_str()); }
WKURLRef WKU(const std::string& s) { return WKURLCreateWithUTF8CString(s.c_str()); }

std::wstring appDir()
{
    wchar_t buf[MAX_PATH * 4];
    DWORD n = GetModuleFileNameW(nullptr, buf, (DWORD)std::size(buf));
    std::wstring p(buf, n);
    return p.substr(0, p.find_last_of(L"\\/"));
}
std::wstring dataDir()
{
    static std::wstring dir;
    if (dir.empty()) {
        PWSTR p = nullptr;
        SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &p);
        dir = std::wstring(p) + L"\\Quicksilver";
        CoTaskMemFree(p);
        SHCreateDirectoryExW(nullptr, dir.c_str(), nullptr);
    }
    return dir;
}
std::wstring downloadsDir()
{
    PWSTR p = nullptr;
    std::wstring out;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Downloads, 0, nullptr, &p))) out = p;
    CoTaskMemFree(p);
    return out;
}
std::string readText(const std::wstring& path)
{
    std::ifstream f(path.c_str(), std::ios::binary);
    if (!f) return {};
    std::stringstream ss;
    ss << f.rdbuf();
    std::string s = ss.str();
    if (s.size() >= 3 && (unsigned char)s[0] == 0xEF && (unsigned char)s[1] == 0xBB && (unsigned char)s[2] == 0xBF) s.erase(0, 3);
    return s;
}
bool writeText(const std::wstring& path, const std::string& data)
{
    std::wstring tmp = path + L".tmp";
    {
        std::ofstream f(tmp.c_str(), std::ios::binary | std::ios::trunc);
        if (!f) return false;
        f.write(data.data(), data.size());
        if (!f) return false;
    }
    return MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING) != 0;
}
std::string fileURL(const std::wstring& path)
{
    std::string p = U(path), out = "file:///";
    for (char c : p) {
        if (c == '\\') out += '/';
        else if (c == ' ') out += "%20";
        else if (c == '#') out += "%23";
        else if (c == '%') out += "%25";
        else out += c;
    }
    return out;
}

HttpResult httpGet(const std::string& url, const std::vector<std::wstring>& headers, size_t limit)
{
    HttpResult r;
    std::string cur = url;
    for (int hop = 0; hop < 8; hop++) {
        std::wstring wu = W(cur);
        URL_COMPONENTS uc = { sizeof(uc) };
        wchar_t host[512] = {}, path[8192] = {};
        uc.lpszHostName = host; uc.dwHostNameLength = 512;
        uc.lpszUrlPath = path; uc.dwUrlPathLength = 8192;
        wchar_t extra[8192] = {};
        uc.lpszExtraInfo = extra; uc.dwExtraInfoLength = 8192;
        if (!WinHttpCrackUrl(wu.c_str(), 0, 0, &uc) || uc.nScheme != INTERNET_SCHEME_HTTPS) { r.error = "Only https addresses can be fetched."; return r; }
        HINTERNET s = WinHttpOpen(L"Quicksilver", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
        HINTERNET c = s ? WinHttpConnect(s, host, uc.nPort, 0) : nullptr;
        std::wstring target = std::wstring(path) + extra;
        HINTERNET q = c ? WinHttpOpenRequest(c, L"GET", target.c_str(), nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, WINHTTP_FLAG_SECURE) : nullptr;
        DWORD noRedirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
        if (q) WinHttpSetOption(q, WINHTTP_OPTION_REDIRECT_POLICY, &noRedirect, sizeof(noRedirect));
        std::wstring hdrs;
        for (auto& h : headers) hdrs += h + L"\r\n";
        bool ok = q && WinHttpSendRequest(q, hdrs.empty() ? WINHTTP_NO_ADDITIONAL_HEADERS : hdrs.c_str(), (DWORD)-1L, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) && WinHttpReceiveResponse(q, nullptr);
        if (!ok) {
            r.error = "Couldn't connect (" + std::to_string(GetLastError()) + ").";
            if (q) WinHttpCloseHandle(q);
            if (c) WinHttpCloseHandle(c);
            if (s) WinHttpCloseHandle(s);
            return r;
        }
        DWORD status = 0, sz = sizeof(status);
        WinHttpQueryHeaders(q, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &status, &sz, WINHTTP_NO_HEADER_INDEX);
        r.status = (int)status;
        if (status >= 300 && status < 400) {
            wchar_t loc[8192] = {};
            DWORD ls = sizeof(loc);
            bool has = WinHttpQueryHeaders(q, WINHTTP_QUERY_LOCATION, WINHTTP_HEADER_NAME_BY_INDEX, loc, &ls, WINHTTP_NO_HEADER_INDEX);
            WinHttpCloseHandle(q); WinHttpCloseHandle(c); WinHttpCloseHandle(s);
            if (!has) { r.error = "Redirect without a destination."; return r; }
            std::string next = U(loc);
            if (next.rfind("/", 0) == 0) next = "https://" + U(host) + next;
            cur = next;
            continue;
        }
        std::string body;
        for (;;) {
            DWORD avail = 0;
            if (!WinHttpQueryDataAvailable(q, &avail) || !avail) break;
            size_t at = body.size();
            body.resize(at + avail);
            DWORD got = 0;
            if (!WinHttpReadData(q, body.data() + at, avail, &got)) { body.resize(at); break; }
            body.resize(at + got);
            if (body.size() > limit) { r.error = "The download is too large."; break; }
        }
        WinHttpCloseHandle(q); WinHttpCloseHandle(c); WinHttpCloseHandle(s);
        r.body = std::move(body);
        return r;
    }
    r.error = "Too many redirects.";
    return r;
}

HttpResponse httpRequest(const std::string& method, const std::string& url, const std::vector<std::pair<std::string, std::string>>& headers,
    const std::string& body, size_t limit, std::function<bool(const std::string&)> allow)
{
    HttpResponse r;
    std::string cur = url, verb = method, data = body;
    for (int hop = 0; hop < 8; hop++) {
        std::wstring wu = W(cur);
        URL_COMPONENTS uc = { sizeof(uc) };
        wchar_t host[512] = {}, path[8192] = {}, extra[8192] = {};
        uc.lpszHostName = host; uc.dwHostNameLength = 512;
        uc.lpszUrlPath = path; uc.dwUrlPathLength = 8192;
        uc.lpszExtraInfo = extra; uc.dwExtraInfoLength = 8192;
        if (!WinHttpCrackUrl(wu.c_str(), 0, 0, &uc) || (uc.nScheme != INTERNET_SCHEME_HTTPS && uc.nScheme != INTERNET_SCHEME_HTTP)) { r.error = "Not an http or https address."; return r; }
        HINTERNET s = WinHttpOpen(L"Quicksilver", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
        HINTERNET c = s ? WinHttpConnect(s, host, uc.nPort, 0) : nullptr;
        std::wstring target = std::wstring(path) + extra;
        HINTERNET q = c ? WinHttpOpenRequest(c, W(verb).c_str(), target.c_str(), nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                                             uc.nScheme == INTERNET_SCHEME_HTTPS ? WINHTTP_FLAG_SECURE : 0) : nullptr;
        auto close = [&] { if (q) WinHttpCloseHandle(q); if (c) WinHttpCloseHandle(c); if (s) WinHttpCloseHandle(s); };
        DWORD never = WINHTTP_OPTION_REDIRECT_POLICY_NEVER, decompress = WINHTTP_DECOMPRESSION_FLAG_ALL;
        if (q) {
            WinHttpSetOption(q, WINHTTP_OPTION_REDIRECT_POLICY, &never, sizeof(never));
            WinHttpSetOption(q, WINHTTP_OPTION_DECOMPRESSION, &decompress, sizeof(decompress));
        }
        std::wstring hdrs;
        for (auto& [k, v] : headers) hdrs += W(k) + L": " + W(v) + L"\r\n";
        bool ok = q && WinHttpSendRequest(q, hdrs.empty() ? WINHTTP_NO_ADDITIONAL_HEADERS : hdrs.c_str(), (DWORD)-1L,
                                          data.empty() ? WINHTTP_NO_REQUEST_DATA : (LPVOID)data.data(), (DWORD)data.size(), (DWORD)data.size(), 0)
                  && WinHttpReceiveResponse(q, nullptr);
        if (!ok) { r.error = "Couldn't connect (" + std::to_string(GetLastError()) + ")."; close(); return r; }
        DWORD status = 0, sz = sizeof(status);
        WinHttpQueryHeaders(q, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &status, &sz, WINHTTP_NO_HEADER_INDEX);
        if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
            wchar_t loc[8192] = {};
            DWORD ls = sizeof(loc);
            bool has = WinHttpQueryHeaders(q, WINHTTP_QUERY_LOCATION, WINHTTP_HEADER_NAME_BY_INDEX, loc, &ls, WINHTTP_NO_HEADER_INDEX);
            close();
            if (!has) { r.error = "Redirect without a destination."; return r; }
            std::string next = U(loc), origin = (uc.nScheme == INTERNET_SCHEME_HTTPS ? "https://" : "http://") + U(host);
            if (uc.nPort != INTERNET_DEFAULT_HTTPS_PORT && uc.nPort != INTERNET_DEFAULT_HTTP_PORT) origin += ":" + std::to_string(uc.nPort);
            if (next.rfind("//", 0) == 0) next = (uc.nScheme == INTERNET_SCHEME_HTTPS ? "https:" : "http:") + next;
            else if (next.rfind("/", 0) == 0) next = origin + next;
            else if (next.find("://") == std::string::npos) next = origin + U(path).substr(0, U(path).rfind('/') + 1) + next;
            if (!allow(next)) { r.error = "Redirected to an address this extension can't reach."; return r; }
            if (status == 303 || ((status == 301 || status == 302) && verb == "POST")) { verb = "GET"; data.clear(); }
            cur = next;
            continue;
        }
        r.status = (int)status;
        r.url = cur;
        wchar_t text[256] = {};
        DWORD ts = sizeof(text);
        if (WinHttpQueryHeaders(q, WINHTTP_QUERY_STATUS_TEXT, WINHTTP_HEADER_NAME_BY_INDEX, text, &ts, WINHTTP_NO_HEADER_INDEX)) r.statusText = U(text);
        DWORD hs = 0;
        WinHttpQueryHeaders(q, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX, WINHTTP_NO_OUTPUT_BUFFER, &hs, WINHTTP_NO_HEADER_INDEX);
        if (hs) {
            std::wstring raw(hs / sizeof(wchar_t), L'\0');
            if (WinHttpQueryHeaders(q, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX, raw.data(), &hs, WINHTTP_NO_HEADER_INDEX)) {
                std::string all = U(raw.c_str());
                size_t at = all.find("\r\n");
                while (at != std::string::npos) {
                    size_t end = all.find("\r\n", at + 2);
                    std::string line = all.substr(at + 2, end == std::string::npos ? std::string::npos : end - at - 2);
                    size_t colon = line.find(':');
                    if (colon != std::string::npos && colon > 0) {
                        std::string v = line.substr(colon + 1);
                        while (!v.empty() && v[0] == ' ') v.erase(0, 1);
                        r.headers.push_back({ line.substr(0, colon), v });
                    }
                    at = end;
                }
            }
        }
        for (;;) {
            DWORD avail = 0;
            if (!WinHttpQueryDataAvailable(q, &avail) || !avail) break;
            size_t at = r.body.size();
            r.body.resize(at + avail);
            DWORD got = 0;
            if (!WinHttpReadData(q, r.body.data() + at, avail, &got)) { r.body.resize(at); break; }
            r.body.resize(at + got);
            if (r.body.size() > limit) { r.error = "The response is too large."; break; }
        }
        close();
        return r;
    }
    r.error = "Too many redirects.";
    return r;
}

std::string sha256hex(const std::string& data)
{
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE h = nullptr;
    unsigned char out[32] = {};
    BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0);
    BCryptCreateHash(alg, &h, nullptr, 0, nullptr, 0, 0);
    BCryptHashData(h, (PUCHAR)data.data(), (ULONG)data.size(), 0);
    BCryptFinishHash(h, out, 32, 0);
    BCryptDestroyHash(h);
    BCryptCloseAlgorithmProvider(alg, 0);
    static const char* hex = "0123456789abcdef";
    std::string s;
    for (unsigned char b : out) { s += hex[b >> 4]; s += hex[b & 15]; }
    return s;
}
std::string base64(const std::string& data)
{
    static const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string o;
    size_t i = 0;
    for (; i + 2 < data.size(); i += 3) {
        unsigned v = ((unsigned char)data[i] << 16) | ((unsigned char)data[i + 1] << 8) | (unsigned char)data[i + 2];
        o += t[v >> 18]; o += t[(v >> 12) & 63]; o += t[(v >> 6) & 63]; o += t[v & 63];
    }
    if (i + 1 == data.size()) { unsigned v = (unsigned char)data[i] << 16; o += t[v >> 18]; o += t[(v >> 12) & 63]; o += "=="; }
    else if (i + 2 == data.size()) { unsigned v = ((unsigned char)data[i] << 16) | ((unsigned char)data[i + 1] << 8); o += t[v >> 18]; o += t[(v >> 12) & 63]; o += t[(v >> 6) & 63]; o += '='; }
    return o;
}

static std::mutex g_uiMutex;
static std::vector<std::function<void()>> g_uiQueue;
extern HWND g_msgWindow;
void onUI(std::function<void()> fn)
{
    {
        std::lock_guard<std::mutex> l(g_uiMutex);
        g_uiQueue.push_back(std::move(fn));
    }
    PostMessageW(g_msgWindow, WM_APP + 1, 0, 0);
}
void runUIQueue()
{
    std::vector<std::function<void()>> q;
    {
        std::lock_guard<std::mutex> l(g_uiMutex);
        q.swap(g_uiQueue);
    }
    for (auto& f : q) f();
}
void inThread(std::function<void()> fn)
{
    std::thread([fn = std::move(fn)] {
        CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        fn();
        CoUninitialize();
    }).detach();
}

std::string capturePNG(HWND hwnd, RECT* screenRect)
{
    RECT r;
    if (screenRect) r = *screenRect;
    else {
        GetClientRect(hwnd, &r);
        MapWindowPoints(hwnd, nullptr, (POINT*)&r, 2);
    }
    int w = r.right - r.left, h = r.bottom - r.top;
    if (w <= 0 || h <= 0) return {};
    HDC screen = GetDC(nullptr), mem = CreateCompatibleDC(screen);
    BITMAPINFO bi = {};
    bi.bmiHeader.biSize = sizeof(bi.bmiHeader);
    bi.bmiHeader.biWidth = w;
    bi.bmiHeader.biHeight = -h;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    void* bits = nullptr;
    HBITMAP bmp = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, &bits, nullptr, 0);
    HGDIOBJ old = SelectObject(mem, bmp);
    BitBlt(mem, 0, 0, w, h, screen, r.left, r.top, SRCCOPY | CAPTUREBLT);
    SelectObject(mem, old);
    std::string png;
    IWICImagingFactory* f = nullptr;
    if (SUCCEEDED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&f)))) {
        IStream* st = nullptr;
        CreateStreamOnHGlobal(nullptr, TRUE, &st);
        IWICBitmapEncoder* enc = nullptr;
        IWICBitmapFrameEncode* fr = nullptr;
        f->CreateEncoder(GUID_ContainerFormatPng, nullptr, &enc);
        enc->Initialize(st, WICBitmapEncoderNoCache);
        enc->CreateNewFrame(&fr, nullptr);
        fr->Initialize(nullptr);
        fr->SetSize(w, h);
        WICPixelFormatGUID fmt = GUID_WICPixelFormat32bppBGR;
        fr->SetPixelFormat(&fmt);
        fr->WritePixels(h, w * 4, w * h * 4, (BYTE*)bits);
        fr->Commit();
        enc->Commit();
        HGLOBAL g = nullptr;
        GetHGlobalFromStream(st, &g);
        STATSTG stat = {};
        st->Stat(&stat, STATFLAG_NONAME);
        void* p = GlobalLock(g);
        png.assign((const char*)p, (size_t)stat.cbSize.QuadPart);
        GlobalUnlock(g);
        fr->Release(); enc->Release(); st->Release(); f->Release();
    }
    DeleteObject(bmp);
    DeleteDC(mem);
    ReleaseDC(nullptr, screen);
    return png;
}

static std::string jsString(JSContextRef ctx, JSValueRef v)
{
    JSStringRef s = JSValueIsString(ctx, v) ? JSValueToStringCopy(ctx, v, nullptr) : JSValueCreateJSONString(ctx, v, 0, nullptr);
    if (!s) return "null";
    size_t n = JSStringGetMaximumUTF8CStringSize(s);
    std::string out(n, '\0');
    out.resize(JSStringGetUTF8CString(s, out.data(), n) - 1);
    JSStringRelease(s);
    return out;
}

bool scriptResult(WKTypeRef r, std::string& out)
{
    if (!r) return false;
    WKTypeID t = WKGetTypeID(r);
    if (t == WKStringGetTypeID()) { out = S((WKStringRef)r); return true; }
    if (t == WKBooleanGetTypeID()) { out = WKBooleanGetValue((WKBooleanRef)r) ? "true" : "false"; return true; }
    if (t == WKDoubleGetTypeID()) { out = json(WKDoubleGetValue((WKDoubleRef)r)).dump(); return true; }
    if (t == WKUInt64GetTypeID()) { out = std::to_string(WKUInt64GetValue((WKUInt64Ref)r)); return true; }
    if (t == WKSerializedScriptValueGetTypeID()) {
        static JSGlobalContextRef ctx = JSGlobalContextCreate(nullptr);
        JSValueRef exc = nullptr;
        JSValueRef v = WKSerializedScriptValueDeserialize((WKSerializedScriptValueRef)r, ctx, &exc);
        if (!v || exc) return false;
        out = jsString(ctx, v);
        return true;
    }
    return false;
}
