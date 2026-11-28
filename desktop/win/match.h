// Chrome extension match patterns ("<all_urls>", "*://*.example.com/path*").
#pragma once
#include <string>
#include "json.hpp"

namespace qsmatch {

inline bool glob(const std::string& pat, const std::string& s, size_t i = 0, size_t j = 0)
{
    while (i < pat.size()) {
        if (pat[i] == '*') {
            for (size_t k = j; k <= s.size(); k++)
                if (glob(pat, s, i + 1, k)) return true;
            return false;
        }
        if (j >= s.size() || pat[i] != s[j]) return false;
        i++, j++;
    }
    return j == s.size();
}

inline bool one(const std::string& p, const std::string& url)
{
    auto scheme = url.substr(0, url.find(':'));
    if (p == "<all_urls>") return scheme == "http" || scheme == "https";
    size_t a = p.find("://");
    if (a == std::string::npos) return false;
    std::string ps = p.substr(0, a), rest = p.substr(a + 3);
    size_t slash = rest.find('/');
    if (slash == std::string::npos) return false;
    std::string ph = rest.substr(0, slash), pp = rest.substr(slash);
    if (ps == "*" ? (scheme != "http" && scheme != "https") : ps != scheme) return false;
    size_t ua = url.find("://");
    if (ua == std::string::npos) return false;
    std::string ur = url.substr(ua + 3);
    size_t us = ur.find_first_of("/?#");
    std::string host = ur.substr(0, us), path = us == std::string::npos ? "/" : ur.substr(us);
    if (auto at = host.rfind('@'); at != std::string::npos) host = host.substr(at + 1);
    if (host.size() && host[0] != '[') { if (auto c = host.rfind(':'); c != std::string::npos) host = host.substr(0, c); }
    for (auto& ch : host) ch = (char)tolower((unsigned char)ch);
    if (auto h = path.find('#'); h != std::string::npos) path = path.substr(0, h);
    if (path.empty() || path[0] == '?') path = "/" + path;
    if (ph != "*") {
        if (ph.rfind("*.", 0) == 0) {
            std::string base = ph.substr(2);
            if (host != base && !(host.size() > base.size() && host.compare(host.size() - base.size() - 1, std::string::npos, "." + base) == 0)) return false;
        } else if (host != ph)
            return false;
    }
    return glob(pp, path);
}

inline bool any(const nlohmann::json& pats, const std::string& url)
{
    if (!pats.is_array()) return false;
    for (auto& p : pats)
        if (p.is_string() && one(p.get<std::string>(), url)) return true;
    return false;
}

}
