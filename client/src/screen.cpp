#include "screen.hpp"

#include <sys/stat.h>

#include <cstdlib>
#include <ctime>
#include <fstream>
#include <tuple>

#include "inkcell/platform/clipboard.hpp"
#include "inkcell/platform/process.hpp"

namespace dss {

using inkcell::KeyCode;
using inkcell::KeyEvent;

// ── settings ─────────────────────────────────────────────────────────────

std::string Settings::path() {
    const char *x = std::getenv("XDG_CONFIG_HOME"), *h = std::getenv("HOME");
    return x && *x ? std::string(x) + "/dss" : std::string(h ? h : ".") + "/.config/dss";
}
Settings Settings::load() {
    Settings s;
    std::ifstream in(path());
    int look = 0, ink = 0;
    in >> look >> ink;
    int still = 0;
    if (in >> still) s.motion = !still;
    if (look || ink) s.look = static_cast<Look>(look < 0 || look > 2 ? 0 : look), s.ink = ink < 0 ? 0 : ink % static_cast<int>(inks().size());
    return s;
}
void Settings::save() const {
    const std::string p = path();
    ::mkdir(p.substr(0, p.rfind('/')).c_str(), 0755);
    std::ofstream(p) << static_cast<int>(look) << ' ' << ink << ' ' << (motion ? 0 : 1) << '\n';
}

// ── requests ─────────────────────────────────────────────────────────────

Screen::Screen(Api a, Settings s) : api(std::move(a)), set(s), clock(static_cast<double>(std::time(nullptr))) {}

void Screen::start() { refresh(); }

void Screen::refresh() {
    api.get("/api/health", [this](const Json &j, const std::string &error) {
        if (error.empty()) health = Health::from(j);
        else { health = {}; health.known = true; health.error = error; }
        wake();
    });
    api.get("/api/answers?limit=100", [this](const Json &j, const std::string &error) {
        if (!error.empty()) return;
        past.clear();
        for (const auto &a : j.items) past.push_back({a["id"].i(), a["parent"].i(), a["ms"].i(), a["query"].str(), a["status"].str(), a["at"].num()});
        wake();
    });
    if (tab == Tab::Library) library(filter);
    if (tab == Tab::Jobs)
        api.get("/api/jobs", [this](const Json &j, const std::string &error) {
            if (!error.empty()) return say(error);
            jobs.clear();
            for (const auto &x : j.items) jobs.push_back(Job::from(x));
            wake();
        });
}

void Screen::ask(const std::string &question, int parent) {
    if (asking_) asking_->store(true);
    now = {};
    now.query = now.question = question;
    now.mode = deep ? "deep" : "fast";
    now.parent = parent;
    now.live = true;
    sel = scroll = follow = 0;
    past_at_ = -1;
    asked_ms_ = ms_;
    typing = false;
    panel = Panel::None;
    reading = false;
    asking_ = api.ask(Api::ask_body(question, deep, parent), [this](const Json &e) {
                          now.event(e);
                          if (e["type"].str() == "check") for (auto &c : now.checks) if (!c.born) c.born = ms_;
                          wake();
                      },
                      [this](const std::string &error) {
                          asking_ = nullptr;
                          if (now.live) now.live = false, now.status = "error", now.note = error.empty() ? "the answer stopped early" : error;
                          refresh();
                          wake();
                      });
}

void Screen::stop() {
    if (!asking_) return;
    asking_->store(true);
    asking_ = nullptr;
    now.live = false;
    now.status = "stopped";
    now.note = "You stopped this one.";
}

void Screen::search(const std::string &query) {
    searched = query;
    finding = true;
    typing = false;
    found.clear();
    found_in.clear();
    found_note.clear();
    row[1] = 0;
    api.get("/api/search?limit=40&q=" + url_encode(query), [this, query](const Json &j, const std::string &error) {
        if (query != searched) return;
        finding = false;
        found_note = error;
        found_ms = j["ms"].i();
        for (const auto &r : j["results"].items) found.push_back(Answer::hit(r));
        for (const auto &s : j["sources"].items) found_in.push_back({s["name"].str(), s["error"].str(), s["results"].i(), 0});
        wake();
    });
}

void Screen::library(const std::string &query) {
    filter = query;
    api.get(query.empty() ? "/api/library?limit=200" : "/api/library?limit=60&q=" + url_encode(query),
            [this, query](const Json &j, const std::string &error) {
                if (!error.empty()) return say(error);
                if (query != filter) return;
                shelf.clear();
                for (const auto &p : (query.empty() ? j["pages"] : j["passages"]).items) {
                    Page x = Page::from(p); // the best passage of each page is enough
                    const bool twice = std::any_of(shelf.begin(), shelf.end(), [&x](const Page &o) { return o.id == x.id; });
                    if (!twice) shelf.push_back(std::move(x));
                }
                row[2] = std::min(row[2], std::max(0, static_cast<int>(shelf.size()) - 1));
                wake();
            });
}

void Screen::crawl(const std::string &typed) {
    const std::string url = typed.find("://") == std::string::npos ? "https://" + typed : typed;
    api.call("POST", "/api/jobs", "{\"url\":" + Json::quote(url) + "}", [this](const Json &, const std::string &error) {
        say(error.empty() ? "The crawl has started." : error);
        refresh();
    });
}

void Screen::open_answer(int id) {
    api.get("/api/answers/" + std::to_string(id), [this](const Json &j, const std::string &error) {
        if (!error.empty()) return say(error);
        stop();
        now = Answer::saved(j);
        sel = scroll = 0;
        tab = Tab::Ask;
        typing = false;
        wake();
    });
}

void Screen::show(const Page &p, const std::string &quote) {
    page = p;
    reading = true;
    typing = false;
    page_scroll = -1; // draw starts at the quote
    std::tie(quote_at, quote_end) = place(page.markdown, quote);
    wake();
}

void Screen::open_page(int id, const std::string &quote) {
    api.get("/api/library/" + std::to_string(id), [this, quote](const Json &j, const std::string &error) {
        if (!error.empty()) return say(error);
        show(Page::from(j), quote);
    });
}

void Screen::read_url(const std::string &url) {
    say("Opening the page");
    api.call("POST", "/api/read", "{\"url\":" + Json::quote(url) + "}", [this](const Json &j, const std::string &error) {
        if (!error.empty()) return say(error);
        const Page p = Page::from(j);
        if (p.status != "ok") return say("Can't read it: " + (p.reason.empty() ? p.status : p.reason));
        toast.clear();
        show(p, "");
    });
}

// ── keys ─────────────────────────────────────────────────────────────────

void Screen::say(const std::string &what) { toast = what; toast_until_ = static_cast<double>(ms_) + 4000; wake(); }

void Screen::go(Tab t) {
    tab = t;
    reading = false;
    panel = Panel::None;
    typing = (t == Tab::Ask && now.query.empty()) || (t == Tab::Search && found.empty()) || (t == Tab::Jobs && jobs.empty());
    refresh();
}

const Source *Screen::chosen() const {
    if (sel < 0 || sel >= static_cast<int>(now.checks.size())) return now.sources.empty() ? nullptr : &now.sources.front();
    const Check &c = now.checks[static_cast<size_t>(sel)];
    return now.source(c.source ? c.source : c.cites.empty() ? 0 : c.cites.front());
}

std::string Screen::link() const {
    const auto at = [this](int t) { return static_cast<size_t>(row[t]); };
    if (reading) return page.url;
    if (tab == Tab::Ask) { const Source *s = chosen(); return s ? s->url : ""; }
    if (tab == Tab::Search && at(1) < found.size()) return found[at(1)].url;
    if (tab == Tab::Library && at(2) < shelf.size()) return shelf[at(2)].url;
    if (tab == Tab::Jobs && at(3) < jobs.size()) return jobs[at(3)].label;
    return "";
}

int Screen::rows() const {
    switch (tab) {
    case Tab::Ask: return static_cast<int>(now.query.empty() ? past.size() : now.checks.size());
    case Tab::Search: return static_cast<int>(found.size());
    case Tab::Library: return static_cast<int>(shelf.size());
    case Tab::Jobs: return static_cast<int>(jobs.size());
    default: return static_cast<int>(health.feeds.size());
    }
}

void Screen::move(int by) {
    if (reading) { page_scroll = std::max(0, page_scroll + by); return; }
    if (panel == Panel::History) { past_row = std::clamp(past_row + by, 0, std::max(0, static_cast<int>(past.size()) - 1)); return; }
    int &at = tab == Tab::Ask && !now.query.empty() ? sel : row[static_cast<int>(tab)];
    if (tab == Tab::Ask && !now.query.empty() && now.checks.empty()) { scroll = std::max(0, scroll + by); return; }
    at = std::clamp(at + by, 0, std::max(0, rows() - 1));
    follow_sel_ = true;
}

void Screen::open_selected() {
    if (panel == Panel::History) {
        if (past_row < static_cast<int>(past.size())) open_answer(past[static_cast<size_t>(past_row)].id);
        panel = Panel::None;
        return;
    }
    const size_t at = static_cast<size_t>(row[static_cast<int>(tab)]);
    if (tab == Tab::Ask && now.query.empty()) { if (at < past.size()) open_answer(past[at].id); }
    else if (tab == Tab::Ask) {
        const Source *s = chosen();
        if (!s) return;
        const std::string quote = sel < static_cast<int>(now.checks.size()) ? now.checks[static_cast<size_t>(sel)].quote : "";
        if (s->page) return open_page(s->page, quote);
        Page p; // an abstract: there is no saved page behind it
        p.url = s->url, p.title = s->title, p.site = s->site, p.via = s->via, p.published = s->published;
        for (const auto &x : s->passages) p.markdown += (x.heading.empty() ? "" : "## " + x.heading + "\n\n") + x.text + "\n\n";
        show(p, quote);
    } else if (tab == Tab::Search && at < found.size()) read_url(found[at].url);
    else if (tab == Tab::Library && at < shelf.size()) open_page(shelf[at].id, filter.empty() ? "" : shelf[at].lead);
}

void Screen::browse() {
    const std::string url = link();
    if (url.rfind("http://", 0) != 0 && url.rfind("https://", 0) != 0) return;
    say(inkcell::platform::spawn_detached({"xdg-open", url}) ? "Opened in your browser." : url);
}

void Screen::copy() {
    std::string what;
    if (reading) what = page.markdown;
    else if (tab == Tab::Ask) what = now.text.empty() ? "" : now.markdown();
    else what = link();
    if (what.empty()) return;
    inkcell::platform::clipboard_set(what);
    say(reading ? "Copied the page." : tab == Tab::Ask ? "Copied the answer with its sources." : "Copied the address.");
}

void Screen::submit() {
    auto &in = input[static_cast<int>(tab)];
    std::string v = in.value;
    while (!v.empty() && v.back() == ' ') v.pop_back();
    while (!v.empty() && v.front() == ' ') v.erase(v.begin());
    if (v.size() < 2 && !(tab == Tab::Library && v.empty())) return;
    typing = false;
    if (tab == Tab::Ask) { ask(v, follow); in = {}; }
    else if (tab == Tab::Search) search(v);
    else if (tab == Tab::Library) { row[2] = 0; library(v); }
    else if (tab == Tab::Jobs) { crawl(v); in = {}; }
}

bool Screen::typed(const KeyEvent &k) {
    auto &in = input[static_cast<int>(tab)];
    const auto fill = [&in](const std::string &v) { in.value = v; in.cursor = static_cast<int>(v.size()); };
    if (k.code == KeyCode::Escape) { typing = false; follow = 0; return true; }
    if (k.code == KeyCode::Enter) { submit(); return true; }
    if (k.code == KeyCode::Tab && tab == Tab::Ask) { deep = !deep; return true; }
    if ((k.code == KeyCode::ArrowUp || k.code == KeyCode::ArrowDown) && tab == Tab::Ask) { // earlier questions
        past_at_ = std::clamp(past_at_ + (k.code == KeyCode::ArrowUp ? 1 : -1), -1, static_cast<int>(past.size()) - 1);
        fill(past_at_ < 0 ? "" : past[static_cast<size_t>(past_at_)].query);
        return true;
    }
    if (k.code == KeyCode::ArrowDown) { typing = false; return true; }
    if (k.code == KeyCode::Character && k.ctrl() && k.ch == 'u') { in = {}; return true; }
    if (k.code == KeyCode::Character && k.ctrl() && k.ch == 'w') {
        std::string v = in.value.substr(0, static_cast<size_t>(in.cursor));
        const std::string rest = in.value.substr(v.size());
        while (!v.empty() && v.back() == ' ') v.pop_back();
        while (!v.empty() && v.back() != ' ') v.pop_back();
        in.value = v + rest;
        in.cursor = static_cast<int>(v.size());
        return true;
    }
    if (k.code == KeyCode::Paste) {
        KeyEvent one = k;
        for (char &c : one.text) if (c == '\n' || c == '\r' || c == '\t') c = ' ';
        in.handle_key(one);
        return true;
    }
    return in.handle_key(k);
}

bool Screen::on_key(const KeyEvent &k) {
    if (k.code == KeyCode::CtrlC) { // the first press stops the answer, the next one leaves
        if (asking_) { stop(); return true; }
        return false;
    }
    if (k.code == KeyCode::Character && k.alt() && k.ch >= '1' && k.ch <= '5') { go(static_cast<Tab>(k.ch - '1')); return true; }
    if (typing && tab != Tab::Health) return typed(k);
    if (panel == Panel::Help) { // every key it lists works from here
        panel = Panel::None;
        if (k.code == KeyCode::Escape || k.utf8() == "?") return true;
    }
    switch (k.code) {
    case KeyCode::Escape:
        if (panel != Panel::None) panel = Panel::None;
        else if (reading) reading = false;
        else if (asking_) stop();
        else if (tab == Tab::Ask) now = {}, sel = scroll = 0;
        return true;
    case KeyCode::Enter: open_selected(); return true;
    case KeyCode::ArrowDown: move(1); return true;
    case KeyCode::ArrowUp: move(-1); return true;
    case KeyCode::PageDown: move(reading ? 20 : 5); return true;
    case KeyCode::PageUp: move(reading ? -20 : -5); return true;
    case KeyCode::Home: move(-1000000); return true;
    case KeyCode::End: move(1000000); return true;
    case KeyCode::Tab: go(static_cast<Tab>((static_cast<int>(tab) + 1) % 5)); return true;
    case KeyCode::BackTab: go(static_cast<Tab>((static_cast<int>(tab) + 4) % 5)); return true;
    case KeyCode::Character: break;
    default: return false;
    }
    if (k.ctrl()) {
        if (k.ch == 'd') move(reading ? 15 : 5);
        else if (k.ch == 'u') move(reading ? -15 : -5);
        else return false;
        return true;
    }
    const std::string c = k.utf8();
    if (c.size() != 1) return false;
    switch (c[0]) {
    case '1': case '2': case '3': case '4': case '5': go(static_cast<Tab>(c[0] - '1')); break;
    case 'j': move(1); break;
    case 'k': move(-1); break;
    case 'g': move(-1000000); break;
    case 'G': move(1000000); break;
    case ' ': move(reading ? 20 : 3); break;
    case 'i': case '/': reading = false; panel = Panel::None; typing = tab != Tab::Health; break;
    case 'f': if (tab == Tab::Ask && now.id && !now.text.empty()) follow = now.id, typing = true, reading = false; break;
    case 'o': browse(); break;
    case 'y': copy(); break;
    case 'w': if (tab == Tab::Ask) panel = panel == Panel::Work ? Panel::None : Panel::Work; break;
    case 'h': panel = panel == Panel::History ? Panel::None : Panel::History; break;
    case '?': panel = Panel::Help; break;
    case 'm': set.motion = !set.motion; set.save(); say(set.motion ? "Motion is on." : "Motion is off."); break;
    case 'l': set.look = static_cast<Look>((static_cast<int>(set.look) + 1) % 3); follow_sel_ = true; set.save(); break;
    case 't': set.ink = (set.ink + 1) % static_cast<int>(inks().size()); set.save(); break;
    case 'r':
        if (tab == Tab::Ask && !now.query.empty() && !asking_) ask(now.query, now.parent);
        else if (tab == Tab::Search && !searched.empty()) search(searched);
        else refresh();
        break;
    case 'a': // turn a search into a question
        if (tab == Tab::Search && !searched.empty()) { tab = Tab::Ask; ask(searched); }
        break;
    case 'x':
        if (asking_) stop();
        else if (tab == Tab::Jobs && row[3] < static_cast<int>(jobs.size()))
            api.call("POST", "/api/jobs/" + std::to_string(jobs[static_cast<size_t>(row[3])].id) + "/stop", "{}",
                     [this](const Json &, const std::string &error) { say(error.empty() ? "Stopped." : error); refresh(); });
        break;
    case 'D':
        if (tab == Tab::Library && !reading && row[2] < static_cast<int>(shelf.size())) {
            const Page &p = shelf[static_cast<size_t>(row[2])];
            if (doomed_ != p.id || toast.empty()) { doomed_ = p.id; say("Press D again to remove " + p.title); break; }
            doomed_ = 0;
            api.call("DELETE", "/api/library/" + std::to_string(p.id), {}, [this, t = p.title](const Json &, const std::string &error) {
                say(error.empty() ? "Removed " + t : error);
                library(filter);
            });
        }
        break;
    case 'q': quit(); break;
    default: return false;
    }
    return true;
}

bool Screen::on_mouse(const KeyEvent &k) {
    using inkcell::MouseButton;
    if (k.mouse_button == MouseButton::WheelUp || k.mouse_button == MouseButton::WheelDown) {
        const int by = k.mouse_button == MouseButton::WheelDown ? 3 : -3;
        if (reading) page_scroll = std::max(0, page_scroll + by);
        else if (tab == Tab::Ask && !now.query.empty() && panel == Panel::None) scroll = std::max(0, scroll + by);
        else move(by);
        return true;
    }
    if (!k.mouse_press || k.mouse_button != MouseButton::Left) return false;
    for (auto it = spots_.rbegin(); it != spots_.rend(); ++it) {
        if (!it->area.contains({k.mouse_x, k.mouse_y})) continue;
        const int arg = it->arg;
        switch (it->what) {
        case kTab: go(static_cast<Tab>(arg)); break;
        case kInput: typing = true; reading = false; break;
        case kSentence: if (sel == arg) open_selected(); else sel = arg; break;
        case kRow: {
            int &at = panel == Panel::History ? past_row : row[static_cast<int>(tab)];
            if (at == arg) open_selected(); else at = arg;
            break;
        }
        case kSource: // the first sentence that uses it
            for (size_t i = 0; i < now.checks.size(); ++i)
                if (now.checks[i].source == arg) { sel = static_cast<int>(i); follow_sel_ = true; break; }
            break;
        }
        return true;
    }
    return false;
}

void Screen::on_tick(inkcell::Tick t) {
    if (gliding_) wake();
    for (const auto &c : now.checks) if (c.born && ms_ - c.born < 260) { wake(); break; }
    const uint64_t before = ms_ / 120;
    ms_ += static_cast<uint64_t>(std::max(0, t.delta_ms));
    if (!toast.empty() && static_cast<double>(ms_) > toast_until_) toast.clear(), wake();
    if (ms_ / 120 == before) return;
    if (now.live || finding) wake();
    if (now.live) now.ms = static_cast<int>(ms_ - asked_ms_);
    if (tab == Tab::Jobs && ++job_wait_ >= 8) { // once a second while something runs
        job_wait_ = 0;
        for (const auto &j : jobs) if (j.state == "running" || j.state == "waiting") { clock = static_cast<double>(std::time(nullptr)); refresh(); break; }
    }
}

} // namespace dss
