#include "screen.hpp"

#include <cmath>
#include <cstdio>
#include <set>

namespace dss {

using inkcell::Point;
using inkcell::Rect;
using inkcell::Surface;

namespace {

std::string n_of(int n, const char *one, const char *many) { return std::to_string(n) + " " + (n == 1 ? one : many); }

std::string took(int ms) {
    char b[32];
    if (ms < 1000) std::snprintf(b, sizeof b, "%d ms", ms);
    else std::snprintf(b, sizeof b, "%.1f s", ms / 1000.0);
    return b;
}

std::string grouped(int n) {
    std::string s = std::to_string(n);
    for (int i = static_cast<int>(s.size()) - 3; i > 0; i -= 3) s.insert(static_cast<size_t>(i), ",");
    return s;
}

std::string ago(double now, double then) {
    const double d = std::max(0.0, now - then);
    if (then <= 0) return "";
    if (d < 90) return "just now";
    if (d < 5400) return std::to_string(static_cast<int>(d / 60 + 0.5)) + " min ago";
    if (d < 129600) return n_of(static_cast<int>(d / 3600 + 0.5), "hour ago", "hours ago");
    return n_of(static_cast<int>(d / 86400 + 0.5), "day ago", "days ago");
}

std::string bar(double part, int w) { // eighths, so short bars still differ
    static const char *const bits[] = {"", "▏", "▎", "▍", "▌", "▋", "▊", "▉"};
    const int eighths = static_cast<int>(std::clamp(part, 0.0, 1.0) * w * 8 + 0.5);
    std::string out;
    for (int i = 0; i < eighths / 8; ++i) out += "█";
    return out + bits[eighths % 8];
}

std::string lower(std::string s) {
    for (char &c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

std::string one_line(std::string s) {
    std::string out;
    for (char c : s) {
        if (c == '\n' || c == '\t' || c == '\r') c = ' ';
        if (c != ' ' || (!out.empty() && out.back() != ' ')) out += c;
    }
    return out;
}

Color shade(const Ink &k, Status s) {
    switch (s) {
    case Status::Supported: return k.ok;
    case Status::Partial: return k.warn;
    case Status::Unsupported: case Status::Conflict: return k.bad;
    default: return k.soft;
    }
}

const char *spin(uint64_t ms) {
    static const char *const f[] = {"⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"};
    return f[ms / 120 % 10];
}

} // namespace

// ── small parts ──────────────────────────────────────────────────────────

int Screen::print(Surface &s, int x, int y, const Line &l, int dx) const {
    x += dx;
    for (const auto &p : l) {
        s.text({x, y}, p.text, p.style);
        x += text::display_width(p.text);
    }
    return x;
}

// The first row of a list that keeps row `at` in view.
int Screen::list_top(int n, int height, int each, int at) const {
    const int fit = std::max(1, height / each);
    return std::clamp(at - fit / 2, 0, std::max(0, n - fit));
}

int Screen::box(Surface &s, Rect r, const inkcell::widgets::InputState &in, const std::string &label, const std::string &hint,
                const std::string &right) const {
    const Ink &k = ink();
    const bool tall = s.height() >= 20;
    const Color edge = typing ? k.accent : k.line, back = typing ? k.panel : k.bg;
    Rect body = {r.x + 1, r.y, r.w - 2, 1};
    if (tall) {
        s.fill({r.x, r.y, r.w, 3}, ' ', k.on(k.body, back));
        s.box({r.x, r.y, r.w, 3}, inkcell::BorderGlyphs::rounded(), k.on(edge, k.bg));
        s.fill({r.x + 1, r.y + 1, r.w - 2, 1}, ' ', k.on(k.body, back));
        body = {r.x + 2, r.y + 1, r.w - 4, 1};
        if (!label.empty()) s.text({r.x + 2, r.y}, " " + label + " ", k.on(typing ? k.accent : k.soft, k.bg));
    } else s.fill(body, ' ', k.on(k.body, back));
    spot({r.x, r.y, r.w, tall ? 3 : 1}, kInput, 0);
    const int rw = text::display_width(right);
    if (rw && body.w > rw + 24) { s.text({body.right() - rw, body.y}, right, k.on(k.soft, back)); body.w -= rw + 2; }
    s.text({body.x, body.y}, "›", k.on(edge, back, true));
    body.x += 2, body.w -= 2;
    if (in.value.empty()) s.text({body.x + (typing ? 1 : 0), body.y}, text::truncate(hint, body.w - 1), k.on(k.soft, back));
    // Show the end of a long line, so the cursor is always in view.
    size_t from = 0;
    const size_t cursor = static_cast<size_t>(in.cursor);
    while (text::display_width(in.value.substr(from, cursor - from)) >= body.w) from += text::utf8_codepoint_len(static_cast<unsigned char>(in.value[from]));
    s.with_clip(body, [&] { s.text({body.x, body.y}, in.value.substr(from), k.on(k.strong, back)); });
    if (typing) {
        const int cx = body.x + text::display_width(in.value.substr(from, cursor - from));
        const size_t n = cursor < in.value.size() ? text::utf8_codepoint_len(static_cast<unsigned char>(in.value[cursor])) : 0;
        s.text({cx, body.y}, n ? in.value.substr(cursor, n) : " ", k.on(k.bg, k.accent));
    }
    return tall ? 3 : 1;
}

void Screen::header(Surface &s) const {
    const Ink &k = ink();
    const int w = s.width();
    s.fill({0, 0, w, 1}, ' ', k.on(k.body, k.panel));
    s.text({0, 0}, " dss ", k.on(k.bg, k.accent, true));
    static const char *const names[] = {"Ask", "Search", "Library", "Jobs", "Health"};
    int x = 6;
    for (int i = 0; i < 5; ++i) {
        const bool on = static_cast<int>(tab) == i;
        const std::string t = w < 64 ? (on ? std::string(" ") + names[i] + " " : " " + std::to_string(i + 1) + " ")
                                     : std::string(" ") + std::to_string(i + 1) + " " + names[i] + " ";
        s.text({x, 0}, t, on ? k.on(k.strong, k.raised, true) : k.on(k.soft, k.panel));
        spot({x, 0, text::display_width(t), 1}, kTab, i);
        x += text::display_width(t) + 1;
    }
    std::vector<Piece> right;
    const auto add = [&](const std::string &t, Color c) { right.push_back({t, k.on(c, k.panel)}); };
    if (!health.known) add("connecting", k.soft);
    else if (!health.app) add("● offline", k.bad);
    else {
        int down = 0;
        for (const auto &p : health.parts) down += !p.up;
        bool model = false;
        for (const auto &c : health.routes) model = model || c.resting == 0;
        add(down ? "● " + n_of(down, "part down", "parts down") : model ? "●" : "● no model", down ? k.bad : model ? k.ok : k.warn);
    }
    const int rw = width(right);
    if (x + rw + 2 <= w) print(s, w - rw - 1, 0, right);
}

// One line about what is going on, never a list of keys: "?" has those.
void Screen::footer(Surface &s) const {
    const Ink &k = ink();
    const int y = s.height() - 1, w = s.width();
    s.fill({0, y, w, 1}, ' ', k.on(k.soft, k.panel));
    std::vector<Piece> right;
    const auto add = [&](const std::string &t, Color c) { right.push_back({t, k.on(c, k.panel)}); };
    if (health.app && w >= 60) {
        const Health::Route *answers = nullptr;
        for (const auto &r : health.routes) {
            if (!r.resting) { answers = &r; break; }
            if (w >= 110) add(r.model + " rests " + std::to_string(r.resting) + " s   ", k.warn);
        }
        if (answers) add(answers->model + "   ", k.soft);
        add(grouped(health.pages) + " pages saved   ", k.soft);
    }
    add("?", k.accent);
    const int rw = width(right);
    print(s, w - rw - 1, y, right);

    const auto of = [](int i, size_t n) { return std::to_string(i + 1) + " of " + std::to_string(n); };
    std::string left;
    Color tone = k.soft;
    if (!toast.empty()) left = toast, tone = k.strong;
    else if (asking_ && tab != Tab::Ask) left = std::string(spin(ms_)) + " still answering: " + one_line(now.query), tone = k.accent;
    else if (reading) left = one_line(page.title);
    else if (tab == Tab::Ask && follow) left = "Follows up on: " + one_line(now.query);
    else if (tab == Tab::Ask && now.live) left = now.reads.empty() ? "" : "last opened: " + now.reads.back().site;
    else if (tab == Tab::Ask && !now.checks.empty()) {
        const Source *src = chosen();
        left = "sentence " + of(sel, now.checks.size()) + (src ? ", from " + one_line(src->title) : "");
    } else if (tab == Tab::Search && !found.empty()) left = "result " + of(row[1], found.size());
    else if (tab == Tab::Library && !shelf.empty()) left = "page " + of(row[2], shelf.size());
    else if (tab == Tab::Jobs) {
        int busy = 0;
        for (const auto &j : jobs) busy += j.state == "running" || j.state == "waiting";
        left = busy ? n_of(busy, "crawl running", "crawls running") : "no crawl running";
    }
    s.text({1, y}, text::truncate(left, w - rw - 4), k.on(tone, k.panel));
}

int Screen::glide(float &shown, int target) const {
    const float d = static_cast<float>(target) - shown;
    if (!moving || !set.motion || std::abs(d) < 0.6f) { shown = static_cast<float>(target); return target; }
    gliding_ = true;
    shown += d * 0.35f;
    return static_cast<int>(shown + 0.5f);
}

void Screen::soften(std::vector<Line> &lines, unsigned long long born) const {
    if (!moving || !set.motion || !born || ms_ >= born + 240) return;
    const double t = static_cast<double>(ms_ - born) / 240;
    for (auto &l : lines) for (auto &p : l) p.style.fg = Ink::mix(p.style.fg, p.style.bg, 0.15 + 0.85 * t);
}

void Screen::draw(Surface &s) const {
    const Ink &k = ink();
    spots_.clear();
    gliding_ = false;
    s.clear(k.of(k.body));
    if (s.width() < 30 || s.height() < 8) { s.text({0, 0}, text::truncate("dss needs 30 x 8", s.width()), k.of(k.soft)); return; }
    header(s);
    footer(s);
    const int pad = s.width() >= 90 ? 2 : 1, gap = s.height() >= 24 ? 1 : 0;
    const Rect body{pad, 1 + gap, s.width() - 2 * pad, s.height() - 2 - gap};
    if (reading) draw_page(s, body);
    else if (tab == Tab::Ask) draw_ask(s, body);
    else if (tab == Tab::Search) draw_search(s, body);
    else if (tab == Tab::Library) draw_library(s, body);
    else if (tab == Tab::Jobs) draw_jobs(s, body);
    else draw_health(s, body);
    if (panel == Panel::Help) draw_help(s);
    if (panel == Panel::History) draw_history(s);
}

// ── ask ──────────────────────────────────────────────────────────────────

void Screen::draw_home(Surface &s, Rect r) const {
    const Ink &k = ink();
    int y = r.y + (r.h > 16 ? 2 : 0);
    const int w = std::min(r.w, 100), x = r.x + (r.w - w) / 2;
    if (health.known && !health.app) {
        s.text({x, y}, "The stack isn't running.", k.of(k.strong, true));
        s.text({x, y + 1}, text::truncate(health.error + ". Start it with: make up", w), k.of(k.soft));
        y += 3;
    } else if (r.h > 12) {
        s.text({x, y}, "Ask something.", k.of(k.strong, true));
        for (const auto &l : flow({{"It searches, opens the best pages, writes an answer from them, and then checks every sentence against the page it cites. Press esc and then ? for the keys.", k.of(k.soft)}}, w))
            print(s, x, ++y, l);
        y += 2;
    }
    if (past.empty()) return;
    s.text({x, y}, "Earlier", k.of(k.accent, true));
    ++y;
    const int top = list_top(static_cast<int>(past.size()), r.bottom() - y, 1, row[0]);
    for (int i = top; i < static_cast<int>(past.size()) && y < r.bottom(); ++i, ++y) {
        const Past &p = past[static_cast<size_t>(i)];
        const bool on = i == row[0] && !typing;
        const Color back = on ? k.raised : k.bg;
        s.fill({x, y, w, 1}, ' ', k.on(k.body, back));
        const bool good = p.status == "answered";
        s.text({x, y}, good ? "✓" : "○", k.on(good ? k.ok : k.warn, back));
        const std::string when = ago(clock, p.at);
        s.text({x + 2, y}, text::truncate((p.parent ? "↳ " : "") + one_line(p.query), w - 16), k.on(on ? k.strong : k.body, back));
        s.text({x + w - text::display_width(when), y}, when, k.on(k.soft, back));
        spot({x, y, w, 1}, kRow, i);
    }
}

void Screen::draw_ask(Surface &s, Rect r) const {
    const Ink &k = ink();
    const std::string label = follow ? "Follow up" : "Ask";
    r.y += box(s, r, input[0], label, follow ? "What else about this?" : "Ask anything", deep ? "deep: more searches, more pages" : "fast");
    r.h = s.height() - 1 - r.y;
    if (now.query.empty()) return draw_home(s, r);

    // Title, one line of facts, one block per checked sentence.
    if (r.h > 14) ++r.y, --r.h;
    for (const auto &l : flow({{one_line(now.query), k.of(k.strong, true)}}, r.w)) { print(s, r.x, r.y++, l); --r.h; if (r.h < 6) break; }
    std::vector<Piece> facts;
    const auto fact = [&](const std::string &t, Color c) { if (!facts.empty()) facts.push_back({"  ", k.of(k.soft)}); facts.push_back({t, k.of(c)}); };
    if (now.live) fact(std::string(spin(ms_)) + " " + (!now.text.empty() ? "writing" : !now.sources.empty() ? "writing" : !now.results.empty() ? "reading" : "searching"), k.accent);
    fact(took(now.ms), k.soft);
    if (!now.reads.empty()) fact("read " + std::to_string(now.pages_read()) + " of " + n_of(static_cast<int>(now.reads.size()), "page", "pages"), k.soft);
    if (!now.searches.empty() && r.w > 70) fact("searched " + n_of(static_cast<int>(now.searches.size()), "source", "sources"), k.soft);
    if (!now.model.empty() && r.w > 90) fact(now.model, k.soft);
    if (now.question != now.query && r.w > 110) fact("understood as: " + now.question, k.soft);
    s.with_clip({r.x, r.y, r.w, 1}, [&] { print(s, r.x, r.y, facts); });
    ++r.y, --r.h;
    if (!now.checks.empty()) {
        int x = r.x;
        for (size_t i = 0; i < now.checks.size() && x < r.x + r.w / 2; ++i, x += 2) {
            const bool on = static_cast<int>(i) == sel;
            s.text({x, r.y}, on ? "▆" : "▃", k.of(shade(k, now.checks[i].status)));
            spot({x, r.y, 2, 1}, kSentence, static_cast<int>(i));
        }
        ++x;
        static const std::pair<Status, const char *> kinds[] = {{Status::Supported, "backed by its source"}, {Status::Partial, "partly"},
            {Status::Unsupported, "not in the source"}, {Status::Conflict, "contradicted"}, {Status::Uncited, "without a source"}};
        for (const auto &c : kinds) {
            const int n = now.count(c.first);
            if (!n) continue;
            const std::string t = std::to_string(n) + " " + c.second;
            if (x + text::display_width(t) > r.right()) break;
            s.text({x, r.y}, t, k.of(shade(k, c.first)));
            x += text::display_width(t) + 2;
        }
        ++r.y, --r.h;
    }
    if (r.h > 8) ++r.y, --r.h;
    if (panel == Panel::Work || (now.live && now.text.empty())) return draw_work(s, r);
    if (now.text.empty() || now.status == "not_in_sources") {
        const bool none = now.status == "nothing_found" || now.status == "not_in_sources";
        for (const auto &l : flow({{none ? "Nothing it could open answers this." : now.status == "no_model" ? "No model could answer." : "No answer.", k.of(k.warn, true)}}, r.w))
            print(s, r.x, r.y++, l);
        for (const auto &l : flow({{now.note, k.of(k.soft)}}, std::min(r.w, 90))) { if (r.y >= r.bottom()) break; print(s, r.x, r.y++, l); }
        ++r.y;
        for (const auto &l : source_list(std::min(r.w, 110))) { if (r.y >= s.height() - 1) break; print(s, r.x, r.y++, l); }
        return;
    }
    if (set.look == Look::Ledger && r.w >= 80) draw_ledger(s, r);
    else if (set.look == Look::Desk && r.w >= 120) draw_desk(s, r);
    else draw_margin(s, r);
}

std::vector<Line> Screen::prose(int w) const {
    const Ink &k = ink();
    const auto tag = [this](size_t at) {
        for (size_t i = 0; i < now.checks.size(); ++i)
            if (at >= now.checks[i].at && at < now.checks[i].at + now.checks[i].len) return static_cast<int>(i);
        return -1;
    };
    const auto status = [this](int t) { return t < 0 ? Status::Checking : now.checks[static_cast<size_t>(t)].status; };
    Markdown md{k, k.bg};
    md.tag = tag;
    md.dress = [&](int t, Style st) {
        const Status c = status(t);
        if (c == Status::Unsupported || c == Status::Conflict) st.fg = Ink::mix(k.bad, st.fg, 0.65);
        if (c == Status::Uncited) st.italic = true;
        if (t >= 0 && t == sel) st.bg = k.raised, st.fg = Ink::mix(k.strong, st.fg, 0.6);
        return st;
    };
    md.cite = [&](int t) {
        const Color c = shade(k, status(t));
        return k.on(Ink::mix(c, k.strong, 0.75), Ink::mix(c, k.bg, t >= 0 && t == sel ? 0.42 : 0.2), true);
    };
    auto out = md.lay(now.text, w);
    if (now.live && !out.empty()) out.back().push_back({"▌", k.of(k.accent)});
    if (now.status == "cut_off" || now.status == "stopped") {
        out.emplace_back();
        for (auto &l : flow({{now.status == "stopped" ? now.note : "The model stopped here. " + now.note, k.of(k.warn)}}, w)) out.push_back(std::move(l));
    }
    return out;
}

// A quote, with the words it shares with the sentence standing out.
std::vector<Piece> Screen::lit(const std::string &quote, const std::string &claim, Color bg) const {
    const Ink &k = ink();
    std::set<std::string> want;
    const auto words_of = [](const std::string &s, const std::function<void(const std::string &, bool)> &each) {
        for (size_t i = 0; i < s.size();) {
            const auto in = [&](size_t n) { const unsigned char c = static_cast<unsigned char>(s[n]); return std::isalnum(c) || c >= 0x80; };
            size_t j = i;
            while (j < s.size() && in(j) == in(i)) ++j;
            each(s.substr(i, j - i), in(i));
            i = j;
        }
    };
    const auto stem = [](std::string w) { w = lower(w); while (w.size() > 4 && (w.back() == 's' || w.back() == 'd' || w.back() == 'e')) w.pop_back(); return w; };
    const auto counts = [](const std::string &w) { return w.size() > 3 || std::isdigit(static_cast<unsigned char>(w[0])); };
    words_of(claim, [&](const std::string &w, bool word) { if (word && counts(w)) want.insert(stem(w)); });
    std::vector<Piece> out;
    words_of(quote, [&](std::string w, bool word) {
        if (!word) w.erase(std::remove_if(w.begin(), w.end(), [](char c) { return c == '*' || c == '`'; }), w.end());
        const bool hit = word && counts(w) && want.count(stem(w));
        out.push_back({w, hit ? k.on(k.strong, bg, true) : k.on(Ink::mix(k.body, k.soft, 0.45), bg)});
    });
    return out;
}

// What a source says about one sentence. `most` lines of the quote, 0 = all of it.
std::vector<Line> Screen::evidence(int i, int w, int most) const {
    const Ink &k = ink();
    const Check &c = now.checks[static_cast<size_t>(i)];
    const Source *src = now.source(c.source ? c.source : c.cites.empty() ? 0 : c.cites.front());
    const Color tone = shade(k, c.status);
    std::vector<Line> out;
    Line head = {{std::string(mark(c.status)) + " ", k.of(tone, true)}};
    if (src) head.push_back({text::truncate(std::to_string(src->n) + " " + src->site, w - 2), k.of(i == sel ? k.strong : k.soft, i == sel)});
    if (c.status != Status::Supported || !src) {
        const int room = w - width(head) - 2;
        const std::string why = !src && !c.cites.empty() ? "there is no source " + std::to_string(c.cites.front()) : c.missing.empty() ? words(c.status) : "not there: " + c.missing.front();
        if (!src) head.push_back({why, k.of(tone)});
        else if (room >= text::display_width(why)) head.push_back({"  " + why, k.of(tone)});
    }
    out.push_back(head);
    if (c.quote.empty()) { soften(out, c.born); return out; }
    auto lines = flow(lit(c.quote, now.text.substr(c.at, c.len), k.bg), w);
    const bool cut = most && static_cast<int>(lines.size()) > most;
    if (cut) lines.resize(static_cast<size_t>(most)), lines.back().push_back({"…", k.of(k.soft)});
    for (auto &l : lines) out.push_back(std::move(l));
    soften(out, c.born);
    return out;
}

std::vector<Line> Screen::source_list(int w) const {
    const Ink &k = ink();
    std::vector<Line> out;
    if (now.sources.empty()) return out;
    const Source *at = chosen();
    out.push_back({{"Sources", k.of(k.accent, true)}});
    for (const auto &s : now.sources) {
        int used = 0;
        for (const auto &c : now.checks) used += std::count(c.cites.begin(), c.cites.end(), s.n) > 0;
        const bool on = at == &s && !now.checks.empty();
        const std::string right = text::truncate(s.site + (s.published.size() >= 10 ? "  " + s.published.substr(0, 10) : ""), w / 2);
        const int tw = w - 5 - text::display_width(right) - 2;
        Line l = {{" " + std::to_string(s.n) + " ", on ? k.on(k.bg, k.accent, true) : k.on(used ? k.strong : k.soft, k.raised, true)},
                  {" " + text::fit_left(one_line(s.title), tw) + "  ", k.of(on ? k.strong : used ? k.body : k.soft, on)},
                  {right, k.of(k.soft)}};
        out.push_back(l);
    }
    return out;
}

// Look one: the answer in a column of its own, what the sources say in the margin beside it.
void Screen::draw_margin(Surface &s, Rect r) const {
    const Ink &k = ink();
    const bool wide = r.w >= 104;
    const int pw = wide ? std::min(88, r.w * 56 / 100) : std::min(r.w, 92);
    const int nx = pw + 4, nw = std::min(r.w - nx, 72);
    std::vector<Line> left = prose(pw), right;
    std::vector<int> first(now.checks.size(), -1), note_at(now.checks.size(), -1), note_of;
    for (size_t y = 0; y < left.size(); ++y)
        for (const auto &p : left[y])
            if (p.tag >= 0 && first[static_cast<size_t>(p.tag)] < 0) first[static_cast<size_t>(p.tag)] = static_cast<int>(y);
    if (wide)
        for (size_t i = 0; i < now.checks.size(); ++i) {
            const size_t want = static_cast<size_t>(std::max(0, first[i]));
            while (right.size() < want) right.emplace_back(), note_of.push_back(-1);
            note_at[i] = static_cast<int>(right.size());
            for (auto &l : evidence(static_cast<int>(i), nw - 2, static_cast<int>(i) == sel ? 0 : 2)) right.push_back(std::move(l)), note_of.push_back(static_cast<int>(i));
            right.emplace_back(), note_of.push_back(-1);
        }
    left.emplace_back();
    for (auto &l : source_list(pw)) left.push_back(std::move(l));

    const int drawer = !wide && !now.checks.empty() && sel < static_cast<int>(now.checks.size()) ? std::clamp(r.h / 3, 3, 8) : 0;
    Rect view = {r.x, r.y, r.w, r.h - drawer};
    const int total = static_cast<int>(std::max(left.size(), right.size()));
    if (follow_sel_ && sel < static_cast<int>(first.size()) && first[static_cast<size_t>(sel)] >= 0) {
        const size_t i = static_cast<size_t>(sel);
        const int top = first[i], low = std::max(top + 2, note_at[i] >= 0 ? std::min(note_at[i] + 5, top + view.h - 1) : 0);
        if (top < scroll) scroll = top;
        if (low >= scroll + view.h) scroll = low - view.h + 1;
    }
    follow_sel_ = false;
    scroll = std::clamp(scroll, 0, std::max(0, total - view.h));
    const int from = glide(scroll_shown_, scroll);
    s.with_clip(view, [&] {
        for (int y = 0; y < view.h; ++y) {
            const size_t at = static_cast<size_t>(y + from);
            if (at < left.size()) {
                print(s, r.x, view.y + y, left[at]);
                int x = r.x;
                for (const auto &p : left[at]) {
                    const int w = text::display_width(p.text);
                    if (p.tag >= 0) spot({x, view.y + y, w, 1}, kSentence, p.tag);
                    x += w;
                }
            }
            if (at < right.size() && note_of[at] >= 0) {
                const int i = note_of[at];
                const Color tone = shade(k, now.checks[static_cast<size_t>(i)].status);
                s.text({r.x + nx - 2, view.y + y}, i == sel ? "┃" : "│", k.of(i == sel ? tone : Ink::mix(tone, k.bg, 0.5)));
                print(s, r.x + nx, view.y + y, right[at]);
                spot({r.x + nx - 2, view.y + y, nw, 1}, kSentence, i);
            }
        }
    });
    if (scroll + view.h < total) s.text({r.right() - 1, view.bottom() - 1}, "↓", k.of(k.soft));
    if (drawer) {
        const Color tone = shade(k, now.checks[static_cast<size_t>(sel)].status);
        s.hline({r.x, view.bottom()}, r.w, "─", k.of(tone));
        int y = view.bottom();
        for (const auto &l : evidence(sel, r.w, drawer - 2)) if (++y < r.bottom()) print(s, r.x, y, l);
    }
}

// Look two: one row per sentence, the claim on the left and its source on the right.
void Screen::draw_ledger(Surface &s, Rect r) const {
    const Ink &k = ink();
    const int cw = (r.w - 7) * 48 / 100, qw = r.w - cw - 7;
    struct Row { int check; std::vector<Line> a, b; };
    std::vector<Row> all;
    size_t at = 0;
    const auto between = [&](size_t to) { // headings and sentences too short to check
        std::string t = one_line(now.text.substr(at, to - at));
        while (!t.empty() && std::string("#*- ").find(t[0]) != std::string::npos) t.erase(0, 1);
        if (t.size() > 1) all.push_back({-1, flow({{t, k.of(k.accent, true)}}, r.w), {}});
    };
    for (size_t i = 0; i < now.checks.size(); ++i) {
        const Check &c = now.checks[i];
        if (c.at > at) between(c.at);
        at = c.at + c.len;
        const bool on = static_cast<int>(i) == sel;
        std::vector<Line> a;
        Markdown md{k, k.bg};
        md.cite = [&](int) { return k.on(Ink::mix(shade(k, c.status), k.strong, 0.75), Ink::mix(shade(k, c.status), k.bg, 0.2), true); };
        if (on) md.dress = [&](int, Style st) { st.fg = k.strong; return st; };
        a = md.lay(now.text.substr(c.at, c.len), cw);
        all.push_back({static_cast<int>(i), a, evidence(static_cast<int>(i), qw, on ? 0 : std::max(2, static_cast<int>(a.size()) - 1))});
    }
    if (at < now.text.size()) between(now.text.size());
    std::vector<int> top;
    int total = 0;
    for (const auto &w : all) { top.push_back(total); total += static_cast<int>(std::max(w.a.size(), w.b.size())) + 1; }
    for (size_t i = 0; follow_sel_ && i < all.size(); ++i)
        if (all[i].check == sel) {
            const int h = static_cast<int>(std::max(all[i].a.size(), all[i].b.size()));
            if (top[i] < scroll) scroll = top[i];
            if (top[i] + h > scroll + r.h) scroll = top[i] + h - r.h;
        }
    follow_sel_ = false;
    scroll = std::clamp(scroll, 0, std::max(0, total - 1 - r.h));
    const int from = glide(scroll_shown_, scroll);
    s.with_clip(r, [&] {
        for (size_t i = 0; i < all.size(); ++i) {
            const int y = r.y + top[i] - from, h = static_cast<int>(std::max(all[i].a.size(), all[i].b.size()));
            if (y + h < r.y || y >= r.bottom()) continue;
            const int c = all[i].check;
            if (c < 0) { for (size_t n = 0; n < all[i].a.size(); ++n) print(s, r.x, y + static_cast<int>(n), all[i].a[n]); continue; }
            const Color tone = shade(k, now.checks[static_cast<size_t>(c)].status);
            const bool on = c == sel;
            for (size_t n = 0; n < all[i].a.size(); ++n) print(s, r.x + 2, y + static_cast<int>(n), all[i].a[n]);
            for (size_t n = 0; n < all[i].b.size(); ++n) print(s, r.x + cw + 6, y + static_cast<int>(n), all[i].b[n]);
            s.vline({r.x, y}, h, on ? "┃" : " ", k.of(k.accent));
            s.vline({r.x + cw + 4, y}, h, on ? "┃" : "│", k.of(on ? tone : Ink::mix(tone, k.bg, 0.5)));
            s.hline({r.x, y + h}, r.w, "─", k.of(Ink::mix(k.line, k.bg, 0.5)));
            spot({r.x, y, r.w, h}, kSentence, c);
        }
    });
}

// Look three: sources, answer and the cited passage side by side.
void Screen::draw_desk(Surface &s, Rect r) const {
    const Ink &k = ink();
    const int sw = std::clamp(r.w / 5, 26, 36), aw = std::min((r.w - sw - 6) * 54 / 100, 92), px = r.x + sw + aw + 6, pw = r.right() - px;
    const Source *at = chosen();
    int y = r.y;
    for (const auto &src : now.sources) {
        if (y + 2 > r.bottom()) break;
        const bool on = at == &src;
        const Color back = on ? k.raised : k.bg;
        s.fill({r.x, y, sw, 2}, ' ', k.on(k.body, back));
        s.text({r.x, y}, " " + std::to_string(src.n) + " ", on ? k.on(k.bg, k.accent, true) : k.on(k.strong, k.raised, true));
        s.text({r.x + 4, y}, text::truncate(one_line(src.title), sw - 5), k.on(on ? k.strong : k.body, back, on));
        s.text({r.x + 4, y + 1}, text::truncate(src.site, sw - 9), k.on(k.soft, back));
        int x = r.x + sw - 1; // one dot per sentence that leans on it
        for (auto c = now.checks.rbegin(); c != now.checks.rend() && x > r.x + sw - 6; ++c)
            if (c->source == src.n) s.text({x--, y + 1}, "•", k.on(shade(k, c->status), back));
        spot({r.x, y, sw, 2}, kSource, src.n);
        y += r.h > 3 * static_cast<int>(now.sources.size()) ? 3 : 2;
    }
    const std::vector<Line> left = prose(aw);
    const int ax = r.x + sw + 2;
    if (follow_sel_)
        for (size_t n = 0; n < left.size(); ++n)
            for (const auto &p : left[n]) if (p.tag == sel) {
                const int line = static_cast<int>(n);
                if (line < scroll) scroll = line;
                if (line >= scroll + r.h) scroll = line - r.h + 1;
            }
    follow_sel_ = false;
    scroll = std::clamp(scroll, 0, std::max(0, static_cast<int>(left.size()) - r.h));
    const int from = glide(scroll_shown_, scroll);
    for (int n = 0; n < r.h && n + from < static_cast<int>(left.size()); ++n) {
        int x = ax;
        for (const auto &p : left[static_cast<size_t>(n + from)]) {
            s.text({x, r.y + n}, p.text, p.style);
            if (p.tag >= 0) spot({x, r.y + n, text::display_width(p.text), 1}, kSentence, p.tag);
            x += text::display_width(p.text);
        }
    }
    if (!at) return;
    s.fill({px - 2, r.y, pw + 2, r.h}, ' ', k.on(k.body, k.panel));
    const Check *c = sel < static_cast<int>(now.checks.size()) ? &now.checks[static_cast<size_t>(sel)] : nullptr;
    y = r.y;
    const auto put = [&](const Line &l) { if (y < r.bottom()) print(s, px, y++, l); };
    for (const auto &l : flow({{at->title, k.on(k.strong, k.panel, true)}}, pw - 1)) put(l);
    put({{text::truncate(at->url, pw - 1), k.on(k.accent, k.panel)}});
    if (c) put({{std::string(mark(c->status)) + " " + words(c->status), k.on(shade(k, c->status), k.panel)}});
    ++y;
    for (const auto &p : at->passages) {
        if (!p.heading.empty()) put({{text::truncate(p.heading, pw - 1), k.on(k.soft, k.panel, true)}});
        const auto quote = c && c->source == at->n ? place(p.text, c->quote) : std::pair<size_t, size_t>{0, 0};
        Markdown md{k, k.panel};
        md.tag = [&](size_t i) { return i >= quote.first && i < quote.second ? 1 : 0; };
        md.dress = [&](int t, Style st) {
            if (t) st.bg = Ink::mix(shade(k, c->status), k.panel, 0.24), st.fg = k.strong;
            else st.fg = Ink::mix(st.fg, k.panel, 0.72);
            return st;
        };
        for (const auto &l : md.lay(p.text, pw - 1)) put(l);
        ++y;
    }
}

// What was searched, which pages opened, and where the time went.
void Screen::draw_work(Surface &s, Rect r) const {
    const Ink &k = ink();
    const bool two = r.w >= 110;
    const int lw = two ? 40 : r.w;
    int y = r.y;
    const auto head = [&](int x, const std::string &t, bool busy) { s.text({x, y}, (busy ? std::string(spin(ms_)) + " " : "") + t, k.of(busy ? k.accent : k.strong, true)); ++y; };
    head(r.x, "Searched", now.live && now.results.empty());
    int most = 1;
    for (const auto &x : now.searches) most = std::max(most, x.results);
    for (const auto &x : now.searches) {
        if (y >= r.bottom()) break;
        s.text({r.x, y}, text::fit_left(x.name, 14), k.of(x.error.empty() ? k.body : k.soft));
        if (x.error.empty()) {
            s.text({r.x + 14, y}, text::fit_right(std::to_string(x.results), 3), k.of(k.strong));
            s.text({r.x + 18, y}, bar(static_cast<double>(x.results) / most, 10), k.of(k.accent));
            s.text({r.x + 29, y}, text::fit_right(took(x.ms), 8), k.of(k.soft));
        } else s.text({r.x + 14, y}, text::truncate(x.error, lw - 15), k.of(k.warn));
        ++y;
    }
    if (!now.times.empty() && y + 7 < r.bottom()) {
        ++y;
        head(r.x, "Time", false);
        static const std::pair<const char *, const char *> steps[] = {{"plan", "plan"}, {"search", "search"}, {"read", "read"}, {"chosen", "choose"}, {"first_word", "first word"}, {"written", "write"}};
        int before = 0;
        for (const auto &t : steps) {
            const auto f = now.times.find(t.first);
            if (f == now.times.end()) continue;
            s.text({r.x, y}, t.second, k.of(k.body));
            s.text({r.x + 18, y}, bar(static_cast<double>(f->second - before) / std::max(1, now.ms), 10), k.of(k.accent));
            s.text({r.x + 29, y}, text::fit_right(took(f->second - before), 8), k.of(k.soft));
            before = f->second;
            ++y;
        }
    }
    const int x = two ? r.x + lw + 3 : r.x, w = r.right() - x;
    y = two ? r.y : y + 1;
    if ((now.results.empty() && now.reads.empty()) || y >= r.bottom()) return;
    head(x, "Opened", now.live && now.sources.empty());
    for (const auto &p : now.reads) {
        if (y >= r.bottom()) break;
        const bool good = p.status == "ok";
        s.text({x, y}, good ? "✓" : p.status == "late" ? "…" : "✗", k.of(good ? k.ok : p.status == "late" ? k.soft : k.warn));
        const std::string right = good ? grouped(p.words) + " words  " + text::fit_right(p.via == "library" ? "saved" : took(p.ms), 7) : p.reason;
        const std::string rt = text::truncate(right, std::max(16, w / 2 - 4));
        s.text({x + 2, y}, text::truncate(p.site, 22), k.of(k.soft));
        const int tx = x + 2 + std::min(23, text::display_width(text::truncate(p.site, 22)) + 1), room = x + w - text::display_width(rt) - 2 - tx;
        if (room > 6) s.text({tx, y}, text::truncate(one_line(p.title), room), k.of(good ? k.body : k.soft));
        s.text({x + w - text::display_width(rt), y}, rt, k.of(good ? k.soft : k.warn));
        ++y;
    }
}

// ── search, library, page ────────────────────────────────────────────────

void Screen::draw_search(Surface &s, Rect r) const {
    const Ink &k = ink();
    r.y += box(s, r, input[1], "Search", "Search without writing an answer", "");
    r.h = s.height() - 1 - r.y;
    if (searched.empty()) { s.text({r.x, r.y + 1}, text::truncate("Ranked results from every source, without a model.", r.w), k.of(k.soft)); return; }
    if (r.h > 12) ++r.y, --r.h;
    Line top;
    if (finding) top = {{std::string(spin(ms_)) + " searching", k.of(k.accent)}};
    else if (!found_note.empty()) top = {{found_note, k.of(k.warn)}};
    else top = {{n_of(static_cast<int>(found.size()), "result", "results") + " in " + took(found_ms) + "  ", k.of(k.strong)}};
    for (const auto &x : found_in)
        top.push_back({"  " + x.name + " ", k.of(k.soft)}), top.push_back({x.error.empty() ? std::to_string(x.results) : x.error, k.of(x.error.empty() ? k.body : k.warn)});
    s.with_clip({r.x, r.y, r.w, 1}, [&] { print(s, r.x, r.y, top); });
    r.y += 2, r.h -= 2;
    const int each = r.h < 12 ? 2 : 4, w = std::min(r.w, 120);
    const int first = list_top(static_cast<int>(found.size()), r.h, each, row[1]);
    for (int i = first, y = r.y; i < static_cast<int>(found.size()) && y < r.bottom(); ++i, y += each) {
        const Hit &h = found[static_cast<size_t>(i)];
        const bool on = i == row[1] && !typing;
        s.with_clip({r.x, y, w, std::min(each, r.bottom() - y)}, [&] {
            if (on) s.vline({r.x, y}, each - (each > 2), "┃", k.of(k.accent));
            s.text({r.x + 2, y}, text::truncate(one_line(h.title), w - 2), k.of(on ? k.strong : k.body, true));
            std::string by;
            for (const auto &f : h.found_by) by += (by.empty() ? "" : ", ") + f;
            s.text({r.x + 2, y + 1}, h.site, k.of(k.accent));
            s.text({r.x + 4 + text::display_width(h.site), y + 1}, "found by " + by + (h.published.size() >= 10 ? "  " + h.published.substr(0, 10) : ""), k.of(k.soft));
            if (each > 2)
                for (const auto &l : flow(lit(one_line(h.snippet), searched, k.bg), w - 2)) { print(s, r.x + 2, y + 2, l); break; }
        });
        spot({r.x, y, w, each}, kRow, i);
    }
}

void Screen::draw_library(Surface &s, Rect r) const {
    const Ink &k = ink();
    r.y += box(s, r, input[2], "Library", "Search the pages you have saved",
               grouped(health.pages) + " pages  " + grouped(health.sites) + " sites  " + grouped(health.words) + " words");
    r.h = s.height() - 1 - r.y;
    if (r.h > 12) ++r.y, --r.h;
    if (shelf.empty()) {
        s.text({r.x, r.y}, text::truncate(filter.empty() ? "Empty. Every page an answer or a crawl reads is kept here." : "Nothing saved matches \"" + filter + "\".", r.w), k.of(k.soft));
        return;
    }
    const bool wide = r.w >= 110;
    const int lw = wide ? r.w * 48 / 100 : r.w;
    const int first = list_top(static_cast<int>(shelf.size()), r.h, 2, row[2]);
    for (int i = first, y = r.y; i < static_cast<int>(shelf.size()) && y < r.bottom(); ++i, y += 2) {
        const Page &p = shelf[static_cast<size_t>(i)];
        const bool on = i == row[2] && !typing;
        const Color back = on ? k.raised : k.bg;
        const int h = std::min(2, r.bottom() - y);
        s.fill({r.x, y, lw, h}, ' ', k.on(k.body, back));
        s.text({r.x + 1, y}, text::truncate(one_line(p.title), lw - 2), k.on(on ? k.strong : k.body, back, on));
        if (h > 1) {
            const std::string right = filter.empty() ? grouped(p.words) + " words  " + ago(clock, p.fetched) : p.heading;
            const std::string rt = text::truncate(right, lw / 2);
            s.text({r.x + 1, y + 1}, text::truncate(p.site, lw - 4 - text::display_width(rt)), k.on(k.accent, back));
            s.text({r.x + lw - 1 - text::display_width(rt), y + 1}, rt, k.on(k.soft, back));
        }
        spot({r.x, y, lw, h}, kRow, i);
    }
    if (!wide) return;
    const Page &p = shelf[static_cast<size_t>(std::min(row[2], static_cast<int>(shelf.size()) - 1))];
    const int x = r.x + lw + 3, w = r.right() - x;
    int y = r.y;
    for (const auto &l : flow({{one_line(p.title), k.of(k.strong, true)}}, w)) print(s, x, y++, l);
    s.text({x, y++}, text::truncate(p.url, w), k.of(k.accent));
    std::string facts = p.author;
    const auto add = [&facts](const std::string &t) { if (!t.empty()) facts += (facts.empty() ? "" : "  ") + t; };
    if (p.published.size() >= 10) add(p.published.substr(0, 10));
    if (p.words) add(grouped(p.words) + " words");
    add(p.language), add(p.via);
    s.text({x, y++}, text::truncate(facts, w), k.of(k.soft));
    ++y;
    const auto body = filter.empty() ? Markdown{k, k.bg}.lay(p.lead, w) : flow(lit(one_line(p.lead), filter, k.bg), w);
    for (const auto &l : body) { if (y >= r.bottom()) break; print(s, x, y++, l); }
    if (y < r.bottom()) s.text({x, y}, "…", k.of(k.soft));
}

void Screen::draw_page(Surface &s, Rect r) const {
    const Ink &k = ink();
    const int w = std::min(r.w, 100), x = r.x + (r.w - w) / 2;
    int y = r.y;
    for (const auto &l : flow({{one_line(page.title), k.of(k.strong, true)}}, w)) { print(s, x, y++, l); if (y > r.y + 2) break; }
    s.text({x, y++}, text::truncate(page.url, w), k.of(k.accent));
    std::string facts;
    const auto add = [&facts](const std::string &t) { if (!t.empty()) facts += (facts.empty() ? "" : "  ") + t; };
    add(page.author);
    if (page.published.size() >= 10) add(page.published.substr(0, 10));
    if (page.words) add(grouped(page.words) + " words");
    if (page.fetched > 0) add("read " + ago(clock, page.fetched));
    s.text({x, y++}, text::truncate(facts, w), k.of(k.soft));
    s.hline({x, y++}, w, "─", k.of(k.line));
    Markdown md{k, k.bg};
    md.tag = [this](size_t at) { return at >= quote_at && at < quote_end ? 1 : -1; };
    md.dress = [&k](int t, Style st) { if (t == 1) st.bg = Ink::mix(k.ok, k.bg, 0.22), st.fg = k.strong; return st; };
    const auto lines = md.lay(page.markdown, w - 1);
    const int h = r.bottom() - y, n = static_cast<int>(lines.size());
    if (page_scroll < 0) {
        page_scroll = 0;
        for (int i = 0; i < n && page_scroll == 0; ++i)
            for (const auto &p : lines[static_cast<size_t>(i)]) if (p.tag == 1) { page_scroll = std::max(0, i - h / 3); break; }
        page_shown_ = static_cast<float>(page_scroll);
    }
    page_scroll = std::clamp(page_scroll, 0, std::max(0, n - h));
    const int from = glide(page_shown_, page_scroll);
    for (int i = 0; i < h && i + from < n; ++i) print(s, x, y + i, lines[static_cast<size_t>(i + from)]);
    if (n > h) { // a thumb on the right edge
        const int size = std::max(1, h * h / n), at = (h - size) * from / std::max(1, n - h);
        s.vline({x + w, y}, h, "│", k.of(k.raised));
        s.vline({x + w, y + at}, size, "┃", k.of(k.soft));
    }
}

// ── jobs, health ─────────────────────────────────────────────────────────

void Screen::draw_jobs(Surface &s, Rect r) const {
    const Ink &k = ink();
    r.y += box(s, r, input[3], "Crawl", "An address: that page and the pages below it", "up to 50 pages");
    r.h = s.height() - 1 - r.y;
    if (r.h > 12) ++r.y, --r.h;
    if (jobs.empty()) { s.text({r.x, r.y}, text::truncate("No crawls yet. They run in the background and fill the library.", r.w), k.of(k.soft)); return; }
    const int w = std::min(r.w, 120), bw = std::clamp(w / 4, 8, 30);
    int y = r.y;
    for (int i = list_top(static_cast<int>(jobs.size()), r.h, 3, row[3]); i < static_cast<int>(jobs.size()) && y < r.bottom(); ++i) {
        const Job &j = jobs[static_cast<size_t>(i)];
        const bool on = i == row[3] && !typing, runs = j.state == "running" || j.state == "waiting", bad = j.state == "failed";
        const Color tone = runs ? k.accent : bad ? k.bad : j.state == "stopped" ? k.warn : k.ok, back = on ? k.raised : k.bg;
        const int y0 = y;
        s.fill({r.x, y, w, 1}, ' ', k.on(k.body, back));
        s.text({r.x, y}, runs ? spin(ms_) : bad ? "✗" : j.state == "stopped" ? "■" : "✓", k.on(tone, back));
        const std::string n = std::to_string(j.read) + " of " + std::to_string(j.total), when = ago(clock, j.updated);
        const int right = r.x + w - 14;
        s.text({r.x + 2, y}, text::truncate(j.label, w - bw - 34), k.on(on ? k.strong : k.body, back, on));
        if (j.total) {
            s.text({right - bw - 12, y}, text::fit_right(n, 11), k.on(k.body, back));
            s.fill({right - bw, y, bw, 1}, "─", k.on(k.line, back));
            s.text({right - bw, y}, bar(static_cast<double>(j.read) / j.total, bw), k.on(tone, back));
        }
        s.text({r.x + w - text::display_width(when), y}, when, k.on(k.soft, back));
        ++y;
        if (!j.error.empty() && y < r.bottom()) s.text({r.x + 2, y++}, text::truncate(j.error, w - 2), k.of(k.bad));
        if (on || runs)
            for (const auto &p : j.last) {
                if (y >= r.bottom()) break;
                const bool good = p.status == "ok";
                const std::string what = good ? grouped(p.words) + " words" : p.reason.empty() ? p.status : p.reason;
                s.text({r.x + 2, y}, good ? "✓" : "✗", k.of(good ? k.ok : k.warn));
                s.text({r.x + 4, y}, text::truncate(p.url, w * 2 / 3), k.of(k.soft));
                s.text({r.x + w - text::display_width(what), y}, what, k.of(good ? k.soft : k.warn));
                ++y;
            }
        spot({r.x, y0, w, y - y0}, kRow, i);
        if (on || runs) ++y;
    }
}

void Screen::draw_health(Surface &s, Rect r) const {
    const Ink &k = ink();
    if (!health.app) {
        s.text({r.x, r.y}, health.known ? "The stack isn't running." : "Asking the stack how it is.", k.of(k.strong, true));
        if (health.known) s.text({r.x, r.y + 1}, text::truncate(health.error + ". Start it with: make up", r.w), k.of(k.soft));
        return;
    }
    const bool two = r.w >= 110;
    const int lw = two ? r.w * 42 / 100 : r.w, rx = two ? r.x + lw + 3 : r.x, rw = r.right() - rx;
    int y = r.y;
    const auto title = [&](int x, const char *t) { if (y < r.bottom()) s.text({x, y}, t, k.of(k.accent, true)); ++y; };
    const auto line = [&](int x, int w, const std::string &name, const std::string &note, const std::string &right, Color dot, Color tone) {
        if (y >= r.bottom()) return;
        const int rt = text::display_width(right);
        s.text({x, y}, "●", k.of(dot));
        const int nw = std::min(w - rt - 4, std::max(14, text::display_width(name)));
        s.text({x + 2, y}, text::truncate(name, nw), k.of(k.body));
        const int room = w - 2 - nw - 2 - rt - 2;
        if (room > 4) s.text({x + 2 + nw + 2, y}, text::truncate(note, room), k.of(tone));
        s.text({x + w - rt, y}, right, k.of(k.soft));
        ++y;
    };
    title(r.x, "Parts");
    for (const auto &p : health.parts) line(r.x, lw, p.name, p.note, p.up ? (p.ms ? took(p.ms) : "") : "down", p.up ? (p.note == "no model key" ? k.warn : k.ok) : k.bad, p.up ? k.soft : k.bad);
    ++y;
    title(r.x, "Models, first to last");
    if (health.routes.empty()) line(r.x, lw, "none", "put a key in .env", "", k.warn, k.warn);
    for (const auto &m : health.routes)
        line(r.x, lw, m.model, m.resting ? m.error : "", m.resting ? "back in " + std::to_string(m.resting) + " s" : n_of(m.ok, "answer", "answers"),
             m.resting ? k.warn : m.ok ? k.ok : k.soft, k.warn);
    ++y;
    title(r.x, "Ranking and checking");
    static const std::pair<const char *, const char *> jobs_of[] = {{"embed", "finds by meaning"}, {"rerank", "puts the best first"}, {"entail", "checks sentences"}};
    for (const auto &m : health.checkers) {
        const char *what = "";
        for (const auto &o : jobs_of) if (m.first == o.first) what = o.second;
        line(r.x, lw, what, "", m.second, m.second == "ready" ? k.ok : k.warn, k.soft);
    }
    ++y;
    title(r.x, "Library");
    if (y < r.bottom())
        s.text({r.x, y++}, text::truncate(grouped(health.pages) + " pages from " + grouped(health.sites) + " sites, " + grouped(health.words) + " words, " +
               n_of(health.answers, "answer", "answers") + (health.unindexed ? ", " + grouped(health.unindexed) + " passages waiting for an index" : ""), lw), k.of(k.body));
    y = two ? r.y : y + 1;
    title(rx, "Sources");
    int slow = 1;
    for (const auto &f : health.feeds) slow = std::max(slow, f.ms);
    const int top = list_top(static_cast<int>(health.feeds.size()), r.bottom() - y, 1, row[4]);
    for (int i = top; i < static_cast<int>(health.feeds.size()) && y < r.bottom(); ++i, ++y) {
        const auto &f = health.feeds[static_cast<size_t>(i)];
        const int all = f.ok + f.failed;
        const Color dot = !f.on ? k.line : f.resting ? k.bad : !all ? k.soft : f.failed > f.ok ? k.warn : k.ok;
        s.text({rx, y}, "●", k.of(dot));
        s.text({rx + 2, y}, text::fit_left(f.name, 14), k.of(f.on ? k.body : k.soft));
        s.text({rx + 17, y}, text::fit_left(f.kind, 10), k.of(k.soft));
        if (!f.on) s.text({rx + 28, y}, "off", k.of(k.soft));
        else if (!all) s.text({rx + 28, y}, "not asked yet", k.of(k.soft));
        else {
            s.text({rx + 28, y}, text::fit_right(std::to_string(f.ok) + "/" + std::to_string(all), 7), k.of(f.failed ? k.warn : k.body));
            s.text({rx + 37, y}, text::fit_right(took(f.ms), 7), k.of(k.soft));
            const int room = rw - 46;
            if (!f.error.empty() && (f.resting || f.failed)) s.text({rx + 46, y}, text::truncate(f.error, room), k.of(k.warn));
            else if (room > 4) s.text({rx + 46, y}, bar(static_cast<double>(f.ms) / slow, std::min(room, 20)), k.of(Ink::mix(k.accent, k.bg, 0.6)));
        }
    }
}

// ── panels ───────────────────────────────────────────────────────────────

// What every key does to the thing that is highlighted right now, then the keys that work anywhere.
void Screen::draw_help(Surface &s) const {
    const Ink &k = ink();
    using Keys = std::vector<std::pair<const char *, std::string>>;
    std::string what = "Keys";
    Keys here;
    const std::string look = set.look == Look::Margin ? "ledger" : set.look == Look::Ledger ? "desk" : "margin";
    const std::string next_ink = inks()[static_cast<size_t>(set.ink + 1) % inks().size()].name;
    if (reading) what = "This page", here = {{"j k", "scroll, space for a screen"}, {"g G", "top and bottom"}, {"o", "open it in your browser"}, {"y", "copy it as markdown"}, {"esc", "back"}};
    else if (tab == Tab::Ask && now.live) what = "While it answers", here = {{"x", "stop"}, {"w", panel == Panel::Work ? "back to the answer" : "what it searched and opened"}, {"j k", "look around already"}, {"l", "show it as " + look}};
    else if (tab == Tab::Ask && !now.query.empty()) {
        const Source *src = chosen();
        what = now.checks.empty() ? "This answer" : "Sentence " + std::to_string(sel + 1);
        if (src) here = {{"enter", "open the source at its quote"}, {"o", "open the source in your browser"}};
        for (auto &x : Keys{{"j k", "next and previous sentence"}, {"f", "ask a follow-up"}, {"y", "copy the answer with its sources"}, {"w", "what it searched and opened"},
                            {"l", "show it as " + look}, {"r", "ask it again"}, {"esc", "close it"}}) here.push_back(std::move(x));
    } else if (tab == Tab::Ask) what = "Earlier questions", here = {{"j k", "move"}, {"enter", "open the saved answer"}};
    else if (tab == Tab::Search) what = "This result", here = {{"enter", "read it here"}, {"o", "open it in your browser"}, {"y", "copy its address"}, {"a", "ask this as a question"}, {"r", "search again"}, {"j k", "move"}};
    else if (tab == Tab::Library) what = "This page", here = {{"enter", "read it here"}, {"o", "open it in your browser"}, {"y", "copy its address"}, {"D", "remove it, asks once"}, {"j k", "move"}};
    else if (tab == Tab::Jobs) what = "This crawl", here = {{"x", "stop it"}, {"o", "open where it started"}, {"j k", "move"}};
    else what = "Health", here = {{"r", "check again"}, {"j k", "move through the sources"}};
    const Keys anywhere = {{"/", tab == Tab::Ask ? "ask something else" : "type here"}, {"1 to 5", "tabs, with alt while typing"}, {"h", "earlier questions"}, {"t", "colours: " + next_ink + " next"},
                           {"m", set.motion ? "motion off" : "motion on"}, {"q", "quit"}};
    const bool marks = tab == Tab::Ask && !now.checks.empty() && !reading;
    const bool two = s.width() >= 104;
    const int lw = 48, w = std::min(s.width() - 2, two ? 2 * lw + 3 : lw + 6);
    const int left = static_cast<int>(here.size()) + 2 + (marks ? 6 : 0), other = static_cast<int>(anywhere.size()) + 2;
    const int h = std::min(s.height() - 2, (two ? std::max(left, other) : left + other) + 2);
    const Rect r{(s.width() - w) / 2, std::max(1, s.height() - 2 - h), w, h};
    s.fill(r, ' ', k.on(k.body, k.panel));
    s.box(r, inkcell::BorderGlyphs::rounded(), k.on(k.line, k.panel));
    int x = r.x + 3, y = r.y + 1;
    const auto column = [&](const std::string &title, const Keys &keys) {
        if (y < r.bottom() - 1) s.text({x, y}, title, k.on(k.strong, k.panel, true));
        ++y;
        for (const auto &key : keys) {
            if (y >= r.bottom() - 1) return;
            s.text({x, y}, key.first, k.on(k.accent, k.panel, true));
            s.text({x + 8, y++}, text::truncate(key.second, std::min(lw, w - 4) - 9), k.on(k.body, k.panel));
        }
        ++y;
    };
    column(what, here);
    if (marks)
        for (Status c : {Status::Supported, Status::Partial, Status::Unsupported, Status::Conflict}) {
            if (y >= r.bottom() - 1) break;
            s.text({x, y}, mark(c), k.on(shade(k, c), k.panel, true));
            s.text({x + 8, y++}, words(c), k.on(k.soft, k.panel));
        }
    if (two) x += lw + 1, y = r.y + 1;
    else if (marks) ++y;
    column("Anywhere", anywhere);
}

void Screen::draw_history(Surface &s) const {
    const Ink &k = ink();
    const int w = std::min(s.width() - 2, 96), h = std::min(s.height() - 4, std::max(4, static_cast<int>(past.size()) + 2));
    const Rect r{(s.width() - w) / 2, 2, w, h};
    s.fill(r, ' ', k.on(k.body, k.panel));
    s.box(r, inkcell::BorderGlyphs::rounded(), k.on(k.accent, k.panel));
    s.text({r.x + 2, r.y}, " Earlier questions ", k.on(k.accent, k.panel, true));
    if (past.empty()) s.text({r.x + 2, r.y + 1}, "None yet.", k.on(k.soft, k.panel));
    const int top = list_top(static_cast<int>(past.size()), h - 2, 1, past_row);
    for (int i = top, y = r.y + 1; i < static_cast<int>(past.size()) && y < r.bottom() - 1; ++i, ++y) {
        const Past &p = past[static_cast<size_t>(i)];
        const Color back = i == past_row ? k.raised : k.panel;
        const std::string when = ago(clock, p.at);
        s.fill({r.x + 1, y, w - 2, 1}, ' ', k.on(k.body, back));
        s.text({r.x + 2, y}, p.status == "answered" ? "✓" : "○", k.on(p.status == "answered" ? k.ok : k.warn, back));
        s.text({r.x + 4, y}, text::truncate((p.parent ? "↳ " : "") + one_line(p.query), w - 20), k.on(i == past_row ? k.strong : k.body, back));
        s.text({r.right() - 2 - text::display_width(when), y}, when, k.on(k.soft, back));
        spot({r.x + 1, y, w - 2, 1}, kRow, i);
    }
}

} // namespace dss
