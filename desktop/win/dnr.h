// Request blocking in the web process: Quicksilver's own list of tracker hosts (third-party requests only) and the
// block and allow rules of extensions' declarativeNetRequest rulesets. Used by the injected bundle.
#pragma once
#include <algorithm>
#include <cctype>
#include <map>
#include <memory>
#include <regex>
#include <set>
#include <string>
#include <unordered_map>
#include <vector>
#include "json.hpp"

namespace qsdnr {
using json = nlohmann::json;

inline std::string lower(std::string s)
{
    for (auto& c : s) c = (char)tolower((unsigned char)c);
    return s;
}

struct Url {
    std::string full, scheme, host;
    bool ok = false;
};
inline Url parse(const std::string& u)
{
    Url r;
    r.full = u;
    size_t p = u.find("://");
    if (p == std::string::npos) return r;
    r.scheme = lower(u.substr(0, p));
    size_t s = p + 3, e = u.find_first_of("/?#", s);
    std::string auth = u.substr(s, e == std::string::npos ? std::string::npos : e - s);
    size_t at = auth.rfind('@');
    if (at != std::string::npos) auth = auth.substr(at + 1);
    if (!auth.empty() && auth[0] == '[') r.host = lower(auth.substr(0, auth.find(']') + 1));
    else r.host = lower(auth.substr(0, auth.find(':')));
    r.ok = !r.host.empty();
    return r;
}

// The registrable part of a host, close enough without the public suffix list: the last two labels, or three under
// a short second-level label such as co.uk.
inline std::string site(const std::string& host)
{
    std::vector<size_t> dots;
    for (size_t i = 0; i < host.size(); i++) if (host[i] == '.') dots.push_back(i);
    if (dots.size() < 2) return host;
    std::string tld = host.substr(dots.back() + 1), second = host.substr(dots[dots.size() - 2] + 1, dots.back() - dots[dots.size() - 2] - 1);
    static const std::set<std::string> shortSecond = { "co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go" };
    if (tld.size() == 2 && shortSecond.count(second) && dots.size() >= 3) return host.substr(dots[dots.size() - 3] + 1);
    return host.substr(dots[dots.size() - 2] + 1);
}
inline bool underDomain(const std::string& host, const std::string& d)
{
    return host == d || (host.size() > d.size() && host.compare(host.size() - d.size(), d.size(), d) == 0 && host[host.size() - d.size() - 1] == '.');
}
inline bool anyDomain(const std::string& host, const std::vector<std::string>& ds)
{
    for (auto& d : ds) if (underDomain(host, d)) return true;
    return false;
}

// declarativeNetRequest urlFilter: || domain anchor, | start or end anchor, ^ separator, * anything.
class Filter {
public:
    explicit Filter(std::string f, bool caseSensitive) : cs(caseSensitive)
    {
        if (f.rfind("||", 0) == 0) { domain = true; f.erase(0, 2); }
        else if (!f.empty() && f[0] == '|') { start = true; f.erase(0, 1); }
        if (!f.empty() && f.back() == '|') { end = true; f.pop_back(); }
        pat = cs ? f : lower(f);
    }
    bool match(const Url& u, const std::string& lowerUrl) const
    {
        const std::string& s = cs ? u.full : lowerUrl;
        if (domain) {
            size_t hs = s.find("://");
            if (hs == std::string::npos) return false;
            hs += 3;
            size_t he = hs + u.host.size();
            for (size_t i = hs; i <= he && i < s.size(); i++) {
                if (i != hs && s[i - 1] != '.') continue;
                if (at(s, 0, i)) return true;
            }
            return false;
        }
        if (start) return at(s, 0, 0);
        for (size_t i = 0; i <= s.size(); i++) if (at(s, 0, i)) return true;
        return false;
    }

private:
    std::string pat;
    bool domain = false, start = false, end = false, cs = false;
    static bool sep(char c) { return !(isalnum((unsigned char)c) || c == '_' || c == '-' || c == '.' || c == '%'); }
    bool at(const std::string& s, size_t pi, size_t si) const
    {
        while (pi < pat.size()) {
            char c = pat[pi];
            if (c == '*') {
                for (size_t k = si; k <= s.size(); k++) if (at(s, pi + 1, k)) return true;
                return false;
            }
            if (c == '^') {
                if (si == s.size()) { pi++; continue; }
                if (!sep(s[si])) return false;
                pi++; si++;
                continue;
            }
            if (si >= s.size() || s[si] != c) return false;
            pi++; si++;
        }
        return !end || si == s.size();
    }
};

enum class Act { Block, Allow, AllowAll, Other };

struct Rule {
    int priority = 1;
    Act act = Act::Other;
    std::unique_ptr<Filter> filter;
    std::unique_ptr<std::regex> regex;
    bool caseSensitive = false;
    std::vector<std::string> reqDomains, noReqDomains, initDomains, noInitDomains;
    int domainType = 0;   // 1 first party, 2 third party
    bool mainFrame = false, subFrame = true, subresources = true;
};

struct Request {
    Url url, initiator;
    std::string lowerUrl;
    int frame = 0;   // 0 a subresource, 1 a main-frame document, 2 a subframe document
    bool thirdParty = false;
};

class Ruleset {
public:
    void add(const json& r)
    {
        if (!r.is_object() || !r.contains("action") || !r["action"].is_object()) return;
        auto rule = std::make_unique<Rule>();
        std::string type = r["action"].value("type", "");
        rule->act = type == "block" ? Act::Block : type == "allow" ? Act::Allow : type == "allowAllRequests" ? Act::AllowAll : Act::Other;
        if (rule->act == Act::Other) return;
        rule->priority = r.value("priority", 1);
        json c = r.value("condition", json::object());
        rule->caseSensitive = c.value("isUrlFilterCaseSensitive", false);
        auto list = [&](std::initializer_list<const char*> keys) {
            std::vector<std::string> out;
            for (auto k : keys) for (auto& d : c.value(k, json::array())) if (d.is_string()) out.push_back(lower(d.get<std::string>()));
            return out;
        };
        rule->reqDomains = list({ "requestDomains" });
        rule->noReqDomains = list({ "excludedRequestDomains" });
        rule->initDomains = list({ "initiatorDomains", "domains" });
        rule->noInitDomains = list({ "excludedInitiatorDomains", "excludedDomains" });
        std::string dt = c.value("domainType", "");
        rule->domainType = dt == "firstParty" ? 1 : dt == "thirdParty" ? 2 : 0;
        std::set<std::string> types, excluded;
        for (auto& t : c.value("resourceTypes", json::array())) if (t.is_string()) types.insert(t.get<std::string>());
        for (auto& t : c.value("excludedResourceTypes", json::array())) if (t.is_string()) excluded.insert(t.get<std::string>());
        static const std::vector<std::string> others = { "stylesheet", "script", "image", "font", "object", "xmlhttprequest", "ping", "csp_report", "media", "websocket", "webtransport", "webbundle", "other" };
        if (types.empty()) {
            rule->mainFrame = false;
            rule->subFrame = !excluded.count("sub_frame");
            rule->subresources = !std::all_of(others.begin(), others.end(), [&](const std::string& t) { return excluded.count(t) > 0; });
        } else {
            rule->mainFrame = types.count("main_frame") > 0;
            rule->subFrame = types.count("sub_frame") > 0;
            rule->subresources = std::any_of(others.begin(), others.end(), [&](const std::string& t) { return types.count(t) > 0; });
        }
        if (rule->act == Act::AllowAll) {
            if (types.empty()) rule->mainFrame = rule->subFrame = true;
            rule->subresources = false;
        }
        std::string key;
        if (c.contains("urlFilter") && c["urlFilter"].is_string()) {
            std::string f = c["urlFilter"].get<std::string>();
            rule->filter = std::make_unique<Filter>(f, rule->caseSensitive);
            if (f.rfind("||", 0) == 0) {
                size_t e = f.find_first_of("^/*|:?", 2);
                key = lower(f.substr(2, e == std::string::npos ? std::string::npos : e - 2));
            }
        } else if (c.contains("regexFilter") && c["regexFilter"].is_string()) {
            try {
                auto flags = std::regex::ECMAScript | std::regex::optimize;
                if (!rule->caseSensitive) flags |= std::regex::icase;
                rule->regex = std::make_unique<std::regex>(c["regexFilter"].get<std::string>(), flags);
            } catch (...) { return; }
        }
        Rule* raw = rule.get();
        all.push_back(std::move(rule));
        if (!key.empty() && key.find('*') == std::string::npos) byHost[key].push_back(raw);
        else if (!raw->reqDomains.empty() && !raw->filter && !raw->regex) for (auto& d : raw->reqDomains) byHost[d].push_back(raw);
        else generic.push_back(raw);
    }
    void addAll(const json& rules)
    {
        if (rules.is_array()) for (auto& r : rules) add(r);
    }
    // The winning rule's action for this request, or Other when nothing matched.
    Act decide(const Request& q) const
    {
        const Rule* best = nullptr;
        auto consider = [&](const Rule* r) {
            if (!matches(*r, q)) return;
            if (!best || r->priority > best->priority || (r->priority == best->priority && rank(r->act) > rank(best->act))) best = r;
        };
        const std::string& h = q.url.host;
        for (size_t i = 0;;) {
            auto it = byHost.find(h.substr(i));
            if (it != byHost.end()) for (auto* r : it->second) consider(r);
            size_t d = h.find('.', i);
            if (d == std::string::npos) break;
            i = d + 1;
        }
        for (auto* r : generic) consider(r);
        return best ? best->act : Act::Other;
    }
    bool empty() const { return all.empty(); }

private:
    std::vector<std::unique_ptr<Rule>> all;
    std::unordered_map<std::string, std::vector<Rule*>> byHost;
    std::vector<Rule*> generic;
    static int rank(Act a) { return a == Act::Allow ? 3 : a == Act::AllowAll ? 2 : a == Act::Block ? 1 : 0; }
    static bool matches(const Rule& r, const Request& q)
    {
        if (q.frame == 1 ? !r.mainFrame : q.frame == 2 ? !r.subFrame : !r.subresources) return false;
        if (r.domainType == 1 && q.thirdParty) return false;
        if (r.domainType == 2 && !q.thirdParty) return false;
        if (!r.reqDomains.empty() && !anyDomain(q.url.host, r.reqDomains)) return false;
        if (anyDomain(q.url.host, r.noReqDomains)) return false;
        if (!r.initDomains.empty() && !anyDomain(q.initiator.host, r.initDomains)) return false;
        if (!q.initiator.host.empty() && anyDomain(q.initiator.host, r.noInitDomains)) return false;
        if (r.filter && !r.filter->match(q.url, q.lowerUrl)) return false;
        if (r.regex && !std::regex_search(q.url.full, *r.regex)) return false;
        return true;
    }
};
}
