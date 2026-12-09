// Tor for private Tor windows: the official tor.exe from the Tor expert bundle, shipped in <app>\tor.
// Only Tor windows use it; their data store sends everything through its SOCKS port (socks5h, so DNS goes through Tor too).
#include "qs.h"
#include <winsock2.h>
#include <ws2tcpip.h>
#include <atomic>
#include <mutex>
#include <regex>
#include <thread>

namespace tor {

static std::atomic<int> g_port { 0 }, g_percent { -1 };
static std::atomic<bool> g_ready { false }, g_failed { false };
static std::mutex g_mutex;
static std::string g_text;
static HANDLE g_proc = nullptr, g_job = nullptr;

static int freePort()
{
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    sockaddr_in a = {};
    a.sin_family = AF_INET;
    inet_pton(AF_INET, "127.0.0.1", &a.sin_addr);
    int port = 0;
    if (bind(s, (sockaddr*)&a, sizeof(a)) == 0) {
        int len = sizeof(a);
        getsockname(s, (sockaddr*)&a, &len);
        port = ntohs(a.sin_port);
    }
    closesocket(s);
    return port ? port : 39150;
}

static void set(const std::string& t)
{
    { std::lock_guard<std::mutex> l(g_mutex); g_text = t; }
    onUI([] {
        for (auto* w : app.wins) if (w->tor) w->sync();
    });
}

static void becameReady()
{
    g_ready = true;
    set("");
    onUI([] {
        for (auto* w : app.wins) {
            if (!w->tor) continue;
            for (auto* t : w->tabs) {
                if (t->pendingURL.empty()) continue;
                WKURLRef u = WKU(t->pendingURL);
                WKPageLoadURL(t->page, u);
                WKRelease(u);
            }
            w->sync();
        }
        selftestNote("tor", "bootstrapped");
    });
}

void start()
{
    if (g_proc) return;
    if (!g_port) g_port = freePort();
    g_failed = false;
    std::wstring dir = appDir() + L"\\tor", exe = dir + L"\\tor.exe";
    if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES) { g_failed = true; set("Tor isn't included in this copy of Quicksilver."); return; }
    std::wstring data = dataDir() + L"\\tor";
    CreateDirectoryW(data.c_str(), nullptr);
    std::wstring cmd = L"\"" + exe + L"\" --SocksPort " + std::to_wstring(g_port.load()) + L" --DataDirectory \"" + data + L"\" --ClientOnly 1 --AvoidDiskWrites 1"
        + (proxyKind() == "http" ? L" --HTTPTunnelPort " + std::to_wstring(g_port.load() + 1) : L"")
        + L" --GeoIPFile \"" + dir + L"\\data\\geoip\" --GeoIPv6File \"" + dir + L"\\data\\geoip6\" --Log \"notice stdout\" --__OwningControllerProcess " + std::to_wstring(GetCurrentProcessId());
    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE rd = nullptr, wr = nullptr;
    CreatePipe(&rd, &wr, &sa, 0);
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = wr;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    PROCESS_INFORMATION pi = {};
    g_job = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION lim = {};
    lim.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(g_job, JobObjectExtendedLimitInformation, &lim, sizeof(lim));
    if (!CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED, nullptr, dir.c_str(), &si, &pi)) {
        CloseHandle(rd); CloseHandle(wr);
        g_failed = true;
        set("Tor couldn't be started.");
        return;
    }
    AssignProcessToJobObject(g_job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    CloseHandle(wr);
    g_proc = pi.hProcess;
    set("Connecting to Tor…");
    std::thread([rd] {
        std::string buf;
        char b[1024];
        DWORD n = 0;
        static const std::regex boot(R"(Bootstrapped (\d+)%[^:]*: ?(.*))");
        while (ReadFile(rd, b, sizeof(b), &n, nullptr) && n) {
            buf.append(b, n);
            size_t nl;
            while ((nl = buf.find('\n')) != std::string::npos) {
                std::string line = buf.substr(0, nl);
                buf.erase(0, nl + 1);
                if (app.selftest) {
                    static std::vector<std::string> recent;
                    recent.push_back(line);
                    if (recent.size() > 60) recent.erase(recent.begin());
                    onUI([copy = recent] { selftestNote("torLog", copy); });
                }
                std::smatch m;
                if (!std::regex_search(line, m, boot)) continue;
                int pct = std::stoi(m[1]);
                g_percent = pct;
                if (pct >= 100) becameReady();
                else set("Connecting to Tor… " + std::to_string(pct) + "%");
            }
        }
        CloseHandle(rd);
        if (!g_ready) { g_failed = true; set("Tor stopped before it connected."); }
        else { g_ready = false; set("Tor stopped. Open a new Tor window to reconnect."); }
        onUI([] {
            if (g_proc) { CloseHandle(g_proc); g_proc = nullptr; }
        });
    }).detach();
}

bool ready() { return g_ready; }
int port() { return g_port; }
// QS_TOR_PROXY=http routes Tor windows through Tor's HTTP CONNECT tunnel instead of SOCKS, for comparing the two in CI.
std::string proxyKind()
{
    char v[16] = {};
    return GetEnvironmentVariableA("QS_TOR_PROXY", v, sizeof(v)) && std::string(v) == "http" ? "http" : "socks5h";
}
std::string proxyURL() { return proxyKind() == "http" ? "http://127.0.0.1:" + std::to_string(g_port + 1) : "socks5h://127.0.0.1:" + std::to_string(g_port); }
std::string status() { std::lock_guard<std::mutex> l(g_mutex); return g_text; }

void stop()
{
    if (g_proc) TerminateProcess(g_proc, 0);
    if (g_job) { CloseHandle(g_job); g_job = nullptr; }
}

}
