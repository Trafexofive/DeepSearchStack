#pragma once
// Colours, and markdown laid out as lines of styled pieces. A piece remembers
// which sentence it belongs to, so an answer can be selected by sentence.

#include <algorithm>
#include <cctype>
#include <functional>
#include <string>
#include <vector>

#include "inkcell/inkcell.hpp"

namespace dss {

using inkcell::Color;
using inkcell::Style;
namespace text = inkcell::text;

struct Ink {
    const char *name;
    Color bg, panel, raised, line, soft, body, strong, accent, ok, warn, bad;

    static Color mix(Color a, Color b, double t) { // t = how much of a
        const auto m = [t](uint8_t x, uint8_t y) { return static_cast<uint8_t>(x * t + y * (1 - t) + 0.5); };
        return Color::rgb(m(a.r, b.r), m(a.g, b.g), m(a.b, b.b));
    }
    Style on(Color fg, Color back, bool bold = false, bool italic = false) const {
        Style s;
        s.fg = fg, s.bg = back, s.bold = bold, s.italic = italic;
        return s;
    }
    Style of(Color fg, bool bold = false) const { return on(fg, bg, bold); }
};

inline const std::vector<Ink> &inks() {
    const auto h = [](uint32_t v) { return Color::hex(v); };
    static const std::vector<Ink> all = {
        {"night", h(0x0f1217), h(0x161b22), h(0x242c37), h(0x313b48), h(0x8290a3), h(0xcfd6df), h(0xf4f6f9), h(0x6cb6ff), h(0x6fce93), h(0xe9b454), h(0xf47c74)},
        {"paper", h(0xfaf7f0), h(0xf1ecdf), h(0xe2dac6), h(0xcfc5ad), h(0x6f6754), h(0x35312a), h(0x14120f), h(0x1f5f9e), h(0x24713f), h(0x8f5b00), h(0xb4332a)},
        {"moss", h(0x0c110e), h(0x131b16), h(0x1f2d25), h(0x2d4036), h(0x7f9a8b), h(0xc6d8cd), h(0xeefaf2), h(0x58e0a0), h(0x8fd66a), h(0xe6c35c), h(0xff8a73)},
    };
    return all;
}

struct Piece {
    std::string text;
    Style style;
    int tag = -1;       // sentence number
    bool solid = false; // never broken, and kept with the word before it
};
using Line = std::vector<Piece>;

inline int width(const Line &l) {
    int w = 0;
    for (const auto &p : l) w += text::display_width(p.text);
    return w;
}

// Break pieces into lines of at most `w` columns. Lines after the first start with `hang` spaces.
inline std::vector<Line> flow(const std::vector<Piece> &in, int w, int hang = 0) {
    w = std::max(w, 2);
    std::vector<Line> out(1);
    int used = 0;
    Line word;
    int word_w = 0;
    std::vector<Piece> gap; // the spaces before `word`
    const auto add = [](Line &l, const Piece &p) {
        if (!l.empty() && l.back().tag == p.tag && !l.back().solid && !p.solid && inkcell::same_style(l.back().style, p.style)) l.back().text += p.text;
        else l.push_back(p);
    };
    const auto next = [&] {
        out.emplace_back();
        used = 0;
        if (hang) out.back().push_back({std::string(static_cast<size_t>(hang), ' '), in.empty() ? Style{} : in.front().style}), used = hang;
    };
    const auto flush = [&] {
        if (word.empty()) return;
        if (used + static_cast<int>(gap.size()) + word_w > w && used > hang) next();
        else for (const auto &g : gap) add(out.back(), g), ++used;
        gap.clear();
        for (const auto &p : word) {
            if (used + text::display_width(p.text) <= w) { add(out.back(), p); used += text::display_width(p.text); continue; }
            for (size_t i = 0; i < p.text.size();) { // one word longer than the line
                const size_t n = std::min(text::utf8_codepoint_len(static_cast<unsigned char>(p.text[i])), p.text.size() - i);
                const std::string g = p.text.substr(i, n);
                const int gw = text::display_width(g);
                if (used + gw > w) next();
                add(out.back(), {g, p.style, p.tag});
                used += gw;
                i += n;
            }
        }
        word.clear();
        word_w = 0;
    };
    for (const auto &p : in) {
        if (p.solid) {
            word.push_back(p);
            word_w += text::display_width(p.text);
            continue;
        }
        for (size_t i = 0; i < p.text.size();) {
            if (p.text[i] == '\n') { flush(); gap.clear(); next(); ++i; continue; }
            if (p.text[i] == ' ') { flush(); if (used > hang || !word.empty()) gap.push_back({" ", p.style, p.tag}); ++i; continue; }
            size_t j = i;
            while (j < p.text.size() && p.text[j] != ' ' && p.text[j] != '\n') ++j;
            add(word, {p.text.substr(i, j - i), p.style, p.tag});
            word_w += text::display_width(p.text.substr(i, j - i));
            i = j;
        }
    }
    flush();
    return out;
}

// Where `quote` stands in `in`, whatever the white space in between. {0, 0} when it isn't there.
inline std::pair<size_t, size_t> place(const std::string &in, const std::string &quote) {
    const auto space = [](char c) { return c == ' ' || c == '\n' || c == '\t' || c == '\r'; };
    std::string q, m;
    for (char c : quote) if (!space(c)) q += c;
    if (q.size() < 8) return {0, 0};
    std::vector<size_t> where;
    for (size_t i = 0; i < in.size(); ++i) if (!space(in[i])) m += in[i], where.push_back(i);
    const size_t hit = m.find(q);
    if (hit == std::string::npos) return {0, 0};
    return {where[hit], where[hit + q.size() - 1] + 1};
}

struct Markdown {
    const Ink &ink;
    Color bg;
    std::function<int(size_t)> tag = nullptr;              // byte offset -> sentence
    std::function<Style(int, Style)> dress = nullptr;      // sentence, style -> style
    std::function<Style(int)> cite = nullptr;              // sentence -> style of its citations; unset: "[1]" is plain text

    std::vector<Line> lay(const std::string &md, int w) const {
        std::vector<Line> out;
        bool code = false, blank = true;
        for (size_t at = 0; at <= md.size();) {
            size_t end = md.find('\n', at);
            if (end == std::string::npos) end = md.size();
            line(out, md, at, end, w, code, blank);
            at = end + 1;
        }
        while (!out.empty() && out.back().empty()) out.pop_back();
        return out;
    }

private:
    Style plain() const { return ink.on(ink.body, bg); }

    void line(std::vector<Line> &out, const std::string &md, size_t at, size_t end, int w, bool &code, bool &blank) const {
        size_t a = at;
        while (a < end && (md[a] == ' ' || md[a] == '\t')) ++a;
        const int depth = static_cast<int>(a - at);
        if (md.compare(a, 3, "```") == 0) { code = !code; if (!blank) out.emplace_back(); blank = true; return; }
        if (code) {
            std::string s = md.substr(at, end - at);
            for (size_t t; (t = s.find('\t')) != std::string::npos;) s.replace(t, 1, "    ");
            const Style st = ink.on(ink.body, Ink::mix(ink.raised, bg, 0.5));
            out.push_back({{text::fit_left("  " + s, w), st}});
            blank = false;
            return;
        }
        if (a == end) { if (!blank) out.emplace_back(); blank = true; return; }
        if (md[a] == '#') {
            size_t n = a;
            while (n < end && md[n] == '#') ++n;
            if (n < end && md[n] == ' ') {
                if (!blank) out.emplace_back();
                push(out, inline_(md, n + 1, end, ink.on(n - a == 1 ? ink.strong : ink.accent, bg, true)), w, 0, "");
                blank = false;
                return;
            }
        }
        if (md[a] == '|') { // a table row: kept as it is, cut at the edge
            if (md.find_first_not_of("|-: \t", a) < end)
                out.push_back({{text::truncate(md.substr(a, end - a), w), ink.on(ink.body, bg)}});
            blank = false;
            return;
        }
        if (md.compare(a, 2, "> ") == 0) {
            push(out, inline_(md, a + 2, end, ink.on(ink.soft, bg, false, true)), w, 2, "▎ ");
            blank = false;
            return;
        }
        size_t n = a;
        while (n < end && std::isdigit(static_cast<unsigned char>(md[n]))) ++n;
        const bool number = n > a && n + 1 < end && (md[n] == '.' || md[n] == ')') && md[n + 1] == ' ';
        const bool bullet = a + 1 < end && (md[a] == '-' || md[a] == '*' || md[a] == '+') && md[a + 1] == ' ';
        if (bullet || number) {
            const std::string lead = std::string(static_cast<size_t>(std::min(depth, 8)), ' ') + (bullet ? "• " : md.substr(a, n - a + 1) + " ");
            push(out, inline_(md, bullet ? a + 2 : n + 2, end, plain()), w, text::display_width(lead), lead);
            blank = false;
            return;
        }
        push(out, inline_(md, a, end, plain()), w, 0, "");
        blank = false;
    }

    void push(std::vector<Line> &out, std::vector<Piece> p, int w, int hang, const std::string &lead) const {
        auto lines = flow(p, w - hang);
        for (size_t i = 0; i < lines.size(); ++i) {
            if (hang) lines[i].insert(lines[i].begin(), {i == 0 || lead == "▎ " ? lead : std::string(static_cast<size_t>(hang), ' '), ink.on(ink.accent, bg)});
            out.push_back(std::move(lines[i]));
        }
    }

    std::vector<Piece> inline_(const std::string &md, size_t at, size_t end, Style base) const {
        std::vector<Piece> out;
        bool bold = false, mono = false;
        const auto put = [&](const std::string &s, size_t where, bool solid = false, const Style *own = nullptr) {
            const int t = tag ? tag(where) : -1;
            Style st = base;
            if (bold) st.bold = true, st.fg = ink.strong;
            if (mono) st.fg = ink.accent;
            if (dress) st = dress(t, st);
            if (own) st = *own;
            if (!out.empty() && out.back().tag == t && !out.back().solid && !solid && inkcell::same_style(out.back().style, st)) out.back().text += s;
            else out.push_back({s, st, t, solid});
        };
        for (size_t i = at; i < end;) {
            const char c = md[i];
            if (c == '`') { mono = !mono; ++i; continue; }
            if (!mono && c == '*' && i + 1 < end && md[i + 1] == '*') { bold = !bold; i += 2; continue; }
            if (!mono && c == '*') { // a lone marker is emphasis when a word touches one side of it only
                const auto word = [&](size_t n) { return n >= at && n < end && md[n] != ' ' && !std::ispunct(static_cast<unsigned char>(md[n])); };
                if (word(i + 1) != (i > at && word(i - 1))) { ++i; continue; }
            }
            if (!mono && c == '!' && i + 1 < end && md[i + 1] == '[') { ++i; continue; } // a picture: its caption
            if (!mono && c == '[') {
                size_t n = i + 1;
                while (n < end && std::isdigit(static_cast<unsigned char>(md[n]))) ++n;
                if (cite && n > i + 1 && n - i <= 3 && n < end && md[n] == ']') {
                    while (!out.empty() && !out.back().solid && !out.back().text.empty() && out.back().text.back() == ' ') out.back().text.pop_back();
                    const Style st = cite(tag ? tag(i) : -1);
                    put(" " + md.substr(i + 1, n - i - 1) + " ", i, true, &st);
                    i = n + 1;
                    continue;
                }
                const size_t close = md.find("](", i);
                const size_t stop = close < end ? md.find(')', close) : std::string::npos;
                if (close < end && stop < end) { // a link: its words
                    for (size_t k = i + 1; k < close; ++k) if (md[k] != '*' && md[k] != '`') put(std::string(1, md[k]), k);
                    i = stop + 1;
                    continue;
                }
            }
            if (c == '\\' && i + 1 < end && std::ispunct(static_cast<unsigned char>(md[i + 1]))) { put(std::string(1, md[i + 1]), i); i += 2; continue; }
            size_t n = std::min(text::utf8_codepoint_len(static_cast<unsigned char>(c)), end - i);
            put(c == '\t' ? " " : md.substr(i, n), i);
            i += n;
        }
        return out;
    }
};

} // namespace dss
