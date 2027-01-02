#pragma once
// What the API sends, as plain structs, and the one place that reads its JSON.

#include <algorithm>
#include <map>
#include <string>
#include <vector>

#include "json.hpp"

namespace dss {

enum class Status { Checking, Supported, Partial, Unsupported, Conflict, Uncited };

inline Status status_of(const std::string &s) {
    return s == "supported" ? Status::Supported : s == "partial" ? Status::Partial : s == "conflict" ? Status::Conflict
           : s == "uncited" ? Status::Uncited : Status::Unsupported;
}
inline const char *mark(Status s) {
    switch (s) {
    case Status::Supported: return "✓";
    case Status::Partial: return "~";
    case Status::Unsupported: return "✗";
    case Status::Conflict: return "≠";
    case Status::Uncited: return "?";
    default: return "·";
    }
}
inline const char *words(Status s) {
    switch (s) {
    case Status::Supported: return "the source says this";
    case Status::Partial: return "the source says part of this";
    case Status::Unsupported: return "the cited source doesn't say this";
    case Status::Conflict: return "the source says something else";
    case Status::Uncited: return "no source is given";
    default: return "checking";
    }
}

struct Check {
    size_t at = 0, len = 0; // bytes of Answer::text
    Status status = Status::Checking;
    std::vector<int> cites;
    int source = 0;
    std::string quote;
    std::vector<std::string> missing;
    unsigned long long born = 0; // when it arrived, for a soft entrance
};

struct Passage { std::string heading, text; double score = 0; };

struct Source {
    int n = 0, page = 0;
    std::string url, title, site, published, via;
    std::vector<Passage> passages;
};

struct Hit { std::string url, title, site, snippet, published; std::vector<std::string> found_by; double score = 0; };

struct Search { std::string name, error; int results = 0, ms = 0; };
struct Read { std::string url, title, site, status, reason, via; int words = 0, ms = 0; };

struct Answer {
    int id = 0, parent = 0, ms = 0, prompt = 0, completion = 0;
    bool live = false;
    double at = 0;
    std::string query, question, mode = "fast", text, status, note, model;
    std::vector<std::string> queries;
    std::vector<Search> searches;
    std::vector<Read> reads;
    std::vector<Hit> results;
    std::vector<Source> sources;
    std::vector<Check> checks; // in the order of the text
    std::map<std::string, int> times;

    int count(Status s) const {
        return static_cast<int>(std::count_if(checks.begin(), checks.end(), [s](const Check &c) { return c.status == s; }));
    }
    const Source *source(int n) const {
        for (const auto &s : sources) if (s.n == n) return &s;
        return nullptr;
    }
    int pages_read() const {
        return static_cast<int>(std::count_if(reads.begin(), reads.end(), [](const Read &r) { return r.status == "ok"; }));
    }

    static std::vector<std::string> strings(const Json &j) {
        std::vector<std::string> out;
        for (const auto &x : j.items) out.push_back(x.str());
        return out;
    }
    static Hit hit(const Json &j) {
        return {j["url"].str(), j["title"].str(), j["site"].str(), j["snippet"].str(), j["published"].str(), strings(j["found_by"]), j["score"].num()};
    }

    void add_check(const Json &j) {
        Check c;
        c.at = static_cast<size_t>(j["at"].num());
        c.len = static_cast<size_t>(j["len"].num());
        c.status = status_of(j["status"].str());
        for (const auto &x : j["cites"].items) c.cites.push_back(x.i());
        c.source = j["source"].i();
        c.quote = j["quote"].str();
        c.missing = strings(j["missing"]);
        const auto place = std::find_if(checks.begin(), checks.end(), [&c](const Check &o) { return o.at > c.at; });
        checks.insert(place, std::move(c));
    }
    void add_sources(const Json &j) {
        sources.clear();
        for (const auto &s : j.items) {
            Source x{s["n"].i(), s["page"].i(), s["url"].str(), s["title"].str(), s["site"].str(), s["published"].str(), s["via"].str(), {}};
            for (const auto &p : s["passages"].items) x.passages.push_back({p["heading"].str(), p["text"].str(), p["score"].num()});
            sources.push_back(std::move(x));
        }
    }
    void finish(const Json &j) {
        status = j["status"].str();
        note = j["note"].str();
        model = j["model"].str();
        ms = j["ms"].i();
        prompt = j["tokens"]["prompt"].i();
        completion = j["tokens"]["completion"].i();
        for (const auto &t : j["times"].fields) times[t.first] = t.second.i();
    }

    // One event of a streamed answer (also the `steps` of a saved one).
    void event(const Json &e) {
        const std::string type = e["type"].str();
        if (type == "plan") question = e["question"].str(), queries = strings(e["queries"]), mode = e["mode"].str(mode);
        else if (type == "source") searches.push_back({e["name"].str(), e["error"].str(), e["results"].i(), e["ms"].i()});
        else if (type == "results") { results.clear(); for (const auto &r : e["results"].items) results.push_back(hit(r)); }
        else if (type == "read") reads.push_back({e["url"].str(), e["title"].str(), e["site"].str(), e["status"].str(), e["reason"].str(),
                                                  e["via"].str(), e["words"].i(), e["ms"].i()});
        else if (type == "sources") add_sources(e["sources"]);
        else if (type == "delta") text += e["text"].str();
        else if (type == "check") add_check(e);
        else if (type == "done") finish(e), id = e["id"].i(), live = false;
    }

    static Answer saved(const Json &j) {
        Answer a;
        a.id = j["id"].i();
        a.parent = j["parent"].i();
        a.query = a.question = j["query"].str();
        a.text = j["answer"].str();
        a.mode = j["mode"].str("fast");
        a.at = j["at"].num();
        for (const auto &e : j["steps"].items) a.event(e);
        a.add_sources(j["sources"]);
        for (const auto &c : j["check"].items) a.add_check(c);
        a.finish(j);
        return a;
    }

    // Markdown to paste elsewhere: the answer and the addresses it cites.
    std::string markdown() const {
        std::string out = "**" + query + "**\n\n" + text + "\n\n";
        for (const auto &s : sources)
            if (text.find("[" + std::to_string(s.n) + "]") != std::string::npos)
                out += "[" + std::to_string(s.n) + "] " + s.title + " <" + s.url + ">\n";
        return out;
    }
};

struct Past { int id = 0, parent = 0, ms = 0; std::string query, status; double at = 0; };

struct Page { // a saved page, or one that was just read
    int id = 0, words = 0;
    std::string url, title, site, author, published, language, via, markdown, lead, status, reason, heading;
    double fetched = 0, score = 0;

    static Page from(const Json &j) {
        Page p;
        p.id = j["page_id"].i(j["id"].i());
        p.words = j["words"].i();
        p.url = j["url"].str(); p.title = j["title"].str(); p.site = j["site"].str(); p.author = j["author"].str();
        p.published = j["published"].str(); p.language = j["language"].str(); p.via = j["via"].str();
        p.markdown = j["markdown"].str(); p.lead = j["lead"].str(j["text"].str()); p.heading = j["heading"].str();
        p.status = j["status"].str("ok"); p.reason = j["reason"].str();
        p.fetched = j["fetched_at"].num(); p.score = j["score"].num();
        if (p.site.empty()) {
            const size_t a = p.url.find("://");
            if (a != std::string::npos) p.site = p.url.substr(a + 3, p.url.find('/', a + 3) - a - 3);
        }
        return p;
    }
};

struct Job {
    int id = 0, total = 0, read = 0, ok = 0;
    std::string label, state, error;
    double created = 0, updated = 0;
    std::vector<Read> last;

    static Job from(const Json &j) {
        Job x{j["id"].i(), j["total"].i(), j["read"].i(), j["ok"].i(), j["label"].str(), j["state"].str(), j["error"].str(),
              j["created_at"].num(), j["updated_at"].num(), {}};
        for (const auto &d : j["last"].items)
            x.last.push_back({d["url"].str(), "", "", d["status"].str(), d["reason"].str(), "", d["words"].i(), 0});
        return x;
    }
};

struct Health {
    bool known = false, app = false;
    std::string error, version;
    struct Part { std::string name, note; bool up = false; int ms = 0; };
    struct Route { std::string model, error; int ok = 0, failed = 0, resting = 0; };
    struct Feed { std::string name, kind, error; bool on = true; int ok = 0, failed = 0, ms = 0, resting = 0; };
    std::vector<Part> parts;
    std::vector<Route> routes;
    std::vector<Feed> feeds;
    std::vector<std::pair<std::string, std::string>> checkers;
    int pages = 0, passages = 0, unindexed = 0, answers = 0, sites = 0, words = 0;

    static Health from(const Json &j) {
        Health h;
        h.known = h.app = true;
        h.version = j["version"].str();
        h.parts.push_back({"app", "", true, 0});
        for (const auto &p : j["parts"].fields) {
            Part x{p.first, p.second["error"].str(), p.second["up"].yes(), p.second["ms"].i()};
            if (p.first == "crawler" && x.up) x.note = p.second["browser"].yes() ? "browser ready" : "no browser";
            if (p.first == "gateway" && p.second["status"].str() == "no_model") x.note = "no model key";
            h.parts.push_back(x);
        }
        for (const auto &r : j["parts"]["gateway"]["chain"].items)
            h.routes.push_back({r["model"].str(), r["last_error"].str(), r["ok"].i(), r["failed"].i(), r["resting_s"].i()});
        for (const auto &s : j["sources"].items)
            h.feeds.push_back({s["name"].str(), s["kind"].str(), s["last_error"].str(), s["on"].yes(), s["ok"].i(), s["failed"].i(),
                               s["ms"].i(), s["resting_s"].i()});
        for (const auto &m : j["models"].fields) h.checkers.emplace_back(m.first, m.second.str());
        const Json &l = j["library"];
        h.pages = l["pages"].i(); h.passages = l["passages"].i(); h.unindexed = l["unindexed"].i();
        h.answers = l["answers"].i(); h.sites = l["sites"].i(); h.words = l["words"].i();
        return h;
    }
};

} // namespace dss
