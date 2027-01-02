// Draws the screen in memory and looks at it. No terminal and no stack needed.

#include <arpa/inet.h>
#include <netinet/in.h>

#include <iostream>
#include <thread>

#include "inkcell/testing/snapshot.hpp"
#include "screen.hpp"

using namespace dss;
namespace it = inkcell::testing;
using inkcell::KeyCode;

static int failed = 0, passed = 0;
#define CHECK(x) ((x) ? ++passed : (++failed, std::cerr << "FAIL line " << __LINE__ << ": " #x "\n", 0))

static const char *const kEvents[] = {
    R"({"type":"plan","question":"How does Raft pick a leader?","queries":["raft leader"],"mode":"fast"})",
    R"({"type":"source","name":"web","results":12,"error":"","ms":420})",
    R"({"type":"source","name":"arxiv","results":0,"error":"too slow","ms":4000})",
    R"({"type":"results","results":[{"url":"https://a.test/raft","title":"Raft explained","site":"a.test","snippet":"s","found_by":["web"],"score":0.9}]})",
    R"({"type":"read","url":"https://a.test/raft","title":"Raft explained","site":"a.test","status":"ok","reason":"","words":1234,"via":"html","ms":310})",
    R"({"type":"read","url":"https://b.test/","title":"Members","site":"b.test","status":"blocked","reason":"the site answered 403","words":0,"via":"","ms":90})",
    R"({"type":"sources","sources":[{"n":1,"page":7,"url":"https://a.test/raft","title":"Raft explained","site":"a.test","via":"html","passages":[{"heading":"Election","text":"Timeouts are random, from 150 to 300 ms.\nThis makes split votes rare.","score":0.9}]}]})",
    R"({"type":"delta","text":"Timeouts are random [1]. "})",
    R"({"type":"delta","text":"Élections take 9 years [1].\n\n- It is **simple**"})",
    R"({"type":"check","at":0,"len":24,"status":"supported","cites":[1],"source":1,"quote":"Timeouts are random, from 150 to 300 ms."})",
    R"({"type":"check","at":25,"len":28,"status":"unsupported","cites":[1],"source":1,"quote":"This makes split votes rare.","missing":["9"]})",
};
static const char *const kDone = R"({"type":"done","id":3,"status":"answered","note":"","ms":8200,"model":"nvidia/m","tokens":{"prompt":9,"completion":5},"times":{"plan":1,"search":900,"read":2000,"first_word":3000,"written":8000}})";

static Screen sample() {
    Api api;
    api.http.at = Address::parse("http://127.0.0.1:1");
    Screen s(api);
    s.typing = false;
    s.now.query = "How does Raft pick a leader?";
    for (const char *e : kEvents) s.now.event(Json::parse(e));
    s.now.event(Json::parse(kDone));
    return s;
}
static std::string at(const Screen &s, int w, int h) { return it::plainText(it::renderScene(s, w, h)); }
static bool has(const std::string &in, const std::string &what) { return in.find(what) != std::string::npos; }

static void json() {
    bool ok = false;
    const Json j = Json::parse(R"({"a":[1,-2.5e1,true,null,"x\n\u00e9\ud83d\ude00"],"b":{}})", &ok);
    CHECK(ok && j["a"].nth(1).num() == -25 && j["a"].nth(2).yes() && !j["a"].nth(3) && j["a"].nth(4).str() == "x\né😀");
    CHECK(j["nope"]["deeper"].nth(4).str("fallback") == "fallback");
    for (const char *bad : {"{", "[1,]", "{\"a\" 1}", "\"open", "tru", "1 2", "[1}", "\"\\u12\""}) { Json::parse(bad, &ok); CHECK(!ok); }
    std::string deep(100000, '[');
    Json::parse(deep, &ok);
    CHECK(!ok);
    const std::string odd = "q\"\\\n\x01 é";
    CHECK(Json::parse(Json::quote(odd)).str() == odd);
}

static void layout() {
    const Ink &k = inks()[0];
    const Markdown md{k, k.bg};
    for (int w : {8, 20, 57})
        for (const auto &l : md.lay("A fairly long line with averyveryverylongwordthatcannotfit and 日本語テキスト.\n\n- one two three four five\n  1. six\n> quoted text here\n```\ncode\n```\n| a | b |", w))
            CHECK(width(l) <= w);
    std::string plain;
    for (const auto &l : md.lay("Use **bold**, *soft*, `a*b`, snake_case, [words](http://x.test/a_b) and 2 * 3.", 200)) for (const auto &p : l) plain += p.text;
    CHECK(plain == "Use bold, soft, a*b, snake_case, words and 2 * 3.");
    const auto q = place("one\n  two   three four", "two three");
    CHECK(q.first == 6 && q.second == 17);
}

static void looks() {
    Screen s = sample();
    std::string t = at(s, 150, 40);
    for (const char *x : {"How does Raft pick a leader?", "1 backed by its source", "1 not in the source", "Élections take 9 years 1 .", "• It is simple", "✓ 1 a.test",
                          "not there: 9", "Raft explained", "8.2 s", "read 1 of 2 pages"})
        CHECK(has(t, x));
    CHECK(s.now.checks.size() == 2 && s.now.text.substr(s.now.checks[1].at, s.now.checks[1].len) == "Élections take 9 years [1].");
    s.set.look = Look::Ledger;
    CHECK(has(at(s, 150, 40), "This makes split votes rare."));
    s.set.look = Look::Desk;
    t = at(s, 150, 40);
    CHECK(has(t, "https://a.test/raft") && has(t, "the source says this"));
    for (int i = 0; i < 3; ++i) // every look, size and colour draws without falling over
        for (int w : {20, 30, 46, 72, 100, 121, 240})
            for (int h : {5, 8, 12, 19, 24, 60}) {
                s.set.look = static_cast<Look>(i), s.set.ink = i, s.sel = i % 2;
                for (Tab tab : {Tab::Ask, Tab::Search, Tab::Library, Tab::Jobs, Tab::Health}) { s.tab = tab; at(s, w, h); }
                s.tab = Tab::Ask;
                for (Panel p : {Panel::Help, Panel::History, Panel::Work, Panel::None}) { s.panel = p; at(s, w, h); }
            }
    ++passed;
}

static void keys() {
    Screen s = sample();
    it::sendText(s, "j");
    CHECK(s.sel == 1);
    it::sendText(s, "jjj");
    CHECK(s.sel == 1);
    it::sendText(s, "k");
    CHECK(s.sel == 0);
    it::sendText(s, "l");
    CHECK(s.set.look == Look::Ledger);
    it::sendText(s, "ll");
    it::sendText(s, "w");
    CHECK(s.panel == Panel::Work && has(at(s, 150, 40), "the site answered 403") && has(at(s, 150, 40), "too slow"));
    it::sendText(s, "w");
    it::sendText(s, "f");
    CHECK(s.typing && s.follow == 3);
    it::sendText(s, "and q?");
    CHECK(s.input[0].value == "and q?" && has(at(s, 100, 30), "Follow up"));
    s.on_key(it::keyCode(KeyCode::Tab));
    CHECK(s.deep);
    s.on_key(it::keyCtrl('w'));
    CHECK(s.input[0].value == "and ");
    s.on_key(it::keyCode(KeyCode::Escape));
    CHECK(!s.typing && s.follow == 0);
    inkcell::KeyEvent alt = it::keyChar('3');
    alt.modifiers = inkcell::ModAlt;
    s.typing = true;
    s.on_key(alt);
    CHECK(s.tab == Tab::Library);
    bool left = false;
    s.quit = [&left] { left = true; };
    s.typing = false;
    it::sendText(s, "q");
    CHECK(left);
}

static void mouse() {
    Screen s = sample();
    const auto f = it::renderScene(s, 150, 40);
    const auto rows = f.plain_rows();
    for (size_t y = 0; y < rows.size(); ++y)
        if (has(rows[y], "lections take 9")) { it::click(s, static_cast<int>(rows[y].find("take")) - 2, static_cast<int>(y)); break; }
    CHECK(s.sel == 1);
}

static void page() {
    Screen s = sample();
    it::sendText(s, "j");
    s.now.sources[0].page = 0; // an abstract opens without asking the stack
    s.on_key(it::keyCode(KeyCode::Enter));
    CHECK(s.reading && s.page.markdown.substr(s.quote_at, s.quote_end - s.quote_at) == "This makes split votes rare.");
    CHECK(has(at(s, 100, 30), "Election"));
    s.on_key(it::keyCode(KeyCode::Escape));
    CHECK(!s.reading);
}

// A server that answers once, in the pieces it is given.
static std::string serve(const std::vector<std::string> &pieces, const std::function<void(const Http &)> &use) {
    const int l = ::socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    socklen_t n = sizeof a;
    ::bind(l, reinterpret_cast<sockaddr *>(&a), sizeof a);
    ::listen(l, 1);
    ::getsockname(l, reinterpret_cast<sockaddr *>(&a), &n);
    std::string asked;
    std::thread t([&] {
        const int c = ::accept(l, nullptr, nullptr);
        char b[4096];
        const ssize_t k = ::recv(c, b, sizeof b, 0);
        if (k > 0) asked.assign(b, static_cast<size_t>(k));
        for (const auto &p : pieces) { ::send(c, p.data(), p.size(), MSG_NOSIGNAL); std::this_thread::sleep_for(std::chrono::milliseconds(15)); }
        ::close(c);
    });
    Http http;
    http.at = Address::parse("http://127.0.0.1:" + std::to_string(ntohs(a.sin_port)));
    http.token = "t";
    use(http);
    t.join();
    ::close(l);
    return asked;
}

static void http() {
    std::string got;
    const std::string asked = serve({"HTTP/1.1 200 OK\r\nTransfer-Enc", "oding: chunked\r\n\r\n6\r\ndata: \r", "\n9\r\n{\"a\":1}\n\n\r\n0\r\n\r\n"}, [&](const Http &h) {
        int events = 0;
        Api::Lines lines;
        const Reply r = h.send("POST", "/x", "{}", 5, nullptr, [&](const std::string &s) { lines.feed(s, [&](const Json &e) { events += e["a"].i(); }); });
        CHECK(r.ok() && r.error.empty() && events == 1);
    });
    CHECK(has(asked, "POST /x HTTP/1.1\r\n") && has(asked, "Bearer t") && has(asked, "Content-Length: 2"));
    serve({"HTTP/1.1 404 Not Found\r\nContent-Length: 22\r\n\r\n{\"detail\":", "\"no page 9\"}"}, [](const Http &h) {
        const Reply r = h.send("GET", "/y");
        CHECK(r.status == 404 && Api::why(r, Json::parse(r.body), true) == "no page 9");
    });
    serve({"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nff\r\nhalf"}, [](const Http &h) { CHECK(h.send("GET", "/").error == "the answer was cut off"); });
    Http nobody;
    nobody.at = Address::parse("http://127.0.0.1:1");
    CHECK(nobody.send("GET", "/").status == 0);
    const Address a = Address::parse("http://box:9/dss/");
    CHECK(a.host == "box" && a.port == "9" && a.base == "/dss");
}

int main() {
    ::setenv("XDG_CONFIG_HOME", "build", 1); // the keys under test save settings
    json(), layout(), looks(), keys(), mouse(), page(), http();
    std::cout << passed << " checks passed" << (failed ? ", " + std::to_string(failed) + " failed" : "") << "\n";
    std::cout.flush();
    std::_Exit(failed ? 1 : 0);
}
