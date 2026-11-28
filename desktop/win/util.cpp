#include "qs.h"
#include <bcrypt.h>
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
