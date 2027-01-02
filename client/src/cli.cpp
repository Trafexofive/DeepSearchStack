// dss ask, search, read, library, crawl, health: the same stack without the
// screen, for scripts and pipes. --json gives the API's own answer.

#include "cli.hpp"

#include <unistd.h>

#include <cstdio>
#include <iostream>

namespace dss {

namespace {

struct Paint {
    bool on = ::isatty(STDOUT_FILENO) && !std::getenv("NO_COLOR");
    std::string operator()(const char *code, const std::string &s) const { return on ? std::string("\x1b[") + code + "m" + s + "\x1b[0m" : s; }
};

const char *colour(Status s) {
    return s == Status::Supported ? "32" : s == Status::Partial || s == Status::Uncited ? "33" : s == Status::Checking ? "2" : "31";
}

int fail(const std::string &why) {
    std::cerr << "dss: " << why << "\n";
    return 1;
}

int ask(const Http &http, const Order &o) {
    const Paint paint;
    Answer a;
    Api::Lines lines;
    std::string all;
    const Reply r = http.send("POST", "/api/ask", Api::ask_body(o.text, o.deep, 0), 90, nullptr, [&](const std::string &piece) {
        lines.feed(piece, [&](const Json &e) {
            a.event(e);
            if (!o.json && e["type"].str() == "delta") std::cout << e["text"].str() << std::flush;
        });
    });
    const std::string error = Api::why(r, Json::parse(r.body), true);
    if (!error.empty()) return fail(error);
    if (o.json) {
        const Reply whole = http.send("GET", "/api/answers/" + std::to_string(a.id));
        std::cout << whole.body << "\n";
        return whole.ok() && a.status == "answered" ? 0 : 1;
    }
    if (a.status != "answered") {
        if (!a.text.empty()) std::cout << "\n";
        return fail(a.status + (a.note.empty() ? "" : ": " + a.note));
    }
    std::cout << "\n\n";
    for (const auto &s : a.sources) std::cout << paint("2", "[" + std::to_string(s.n) + "] ") << s.title << paint("2", "  " + s.url) << "\n";
    bool head = false;
    for (const auto &c : a.checks) { // only what needs a second look
        if (c.status == Status::Supported) continue;
        if (!head) std::cout << "\n" << paint("1", "Check these yourself") << "\n";
        head = true;
        std::cout << paint(colour(c.status), std::string(mark(c.status)) + " " + words(c.status)) << ": " << a.text.substr(c.at, c.len) << "\n";
    }
    std::cout << "\n" << paint("2", std::to_string(a.count(Status::Supported)) + " of " + std::to_string(a.checks.size()) + " sentences backed by their source, " +
                                    std::to_string(a.ms / 1000) + "." + std::to_string(a.ms / 100 % 10) + " s, " + a.model) << "\n";
    return 0;
}

} // namespace

int run(const Http &http, const Order &o) {
    const Paint paint;
    if (o.verb == "ask") return ask(http, o);
    std::string method = "GET", path, body;
    if (o.verb == "search") path = "/api/search?q=" + url_encode(o.text);
    else if (o.verb == "library") path = o.text.empty() ? "/api/library" : "/api/library?q=" + url_encode(o.text);
    else if (o.verb == "health") path = "/api/health";
    else if (o.verb == "read") method = "POST", path = "/api/read", body = "{\"url\":" + Json::quote(o.text) + "}";
    else method = "POST", path = "/api/jobs", body = "{\"url\":" + Json::quote(o.text) + "}";
    const Reply r = http.send(method, path, body, 60);
    bool parsed = false;
    const Json j = Json::parse(r.body, &parsed);
    const std::string error = Api::why(r, j, parsed);
    if (!error.empty()) return fail(error);
    if (o.json) { std::cout << r.body << "\n"; return 0; }

    if (o.verb == "search") {
        for (const auto &x : j["results"].items) {
            const Hit h = Answer::hit(x);
            std::cout << paint("1", h.title) << "\n  " << paint("36", h.url) << "\n";
            if (!h.snippet.empty()) std::cout << "  " << h.snippet << "\n";
        }
        return j["results"].items.empty() ? fail("nothing found") : 0;
    }
    if (o.verb == "read") {
        const Page p = Page::from(j);
        if (p.status != "ok") return fail(p.status + (p.reason.empty() ? "" : ": " + p.reason));
        std::cout << p.markdown << "\n";
        return 0;
    }
    if (o.verb == "library") {
        for (const auto &x : (o.text.empty() ? j["pages"] : j["passages"]).items) {
            const Page p = Page::from(x);
            std::cout << paint("1", p.title) << "\n  " << paint("36", p.url) << "\n";
            if (!o.text.empty()) std::cout << "  " << p.lead << "\n";
        }
        return 0;
    }
    if (o.verb == "crawl") { std::cout << "crawl " << j["id"].i() << " has started\n"; return 0; }
    const Health h = Health::from(j);
    bool good = true;
    for (const auto &p : h.parts) {
        good = good && p.up;
        std::cout << paint(p.up ? "32" : "31", p.up ? "up    " : "down  ") << p.name << (p.note.empty() ? "" : "  " + p.note) << "\n";
    }
    for (const auto &m : h.routes) std::cout << paint(m.resting ? "33" : "32", m.resting ? "rests " : "model ") << m.model << (m.resting ? "  " + m.error : "") << "\n";
    for (const auto &m : h.checkers) std::cout << paint(m.second == "ready" ? "32" : "33", "local ") << m.first << "  " << m.second << "\n";
    std::cout << h.pages << " pages, " << h.answers << " answers saved\n";
    return good ? 0 : 1;
}

} // namespace dss
