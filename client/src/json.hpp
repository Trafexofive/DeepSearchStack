#pragma once
// Just enough JSON for one API we also own: parse, look things up without
// throwing, and quote a string.

#include <cstdio>
#include <cstdlib>
#include <string>
#include <utility>
#include <vector>

namespace dss {

class Json {
public:
    enum class Kind { Null, Bool, Number, String, Array, Object };

    Kind kind = Kind::Null;
    double number = 0;
    std::string text;
    std::vector<Json> items;
    std::vector<std::pair<std::string, Json>> fields;

    explicit operator bool() const { return kind != Kind::Null; }

    // A missing key or index gives Null, so a chain of lookups needs no checks.
    const Json &operator[](const char *key) const {
        for (const auto &f : fields)
            if (f.first == key) return f.second;
        return none();
    }
    const Json &nth(size_t i) const { return i < items.size() ? items[i] : none(); }

    std::string str(const std::string &fallback = {}) const { return kind == Kind::String ? text : fallback; }
    double num(double fallback = 0) const { return kind == Kind::Number ? number : fallback; }
    int i(int fallback = 0) const { return kind == Kind::Number ? static_cast<int>(number) : fallback; }
    bool yes() const { return kind == Kind::Bool && number != 0; }

    static Json parse(const std::string &s, bool *ok = nullptr) {
        Reader r{s};
        Json out = r.value(0);
        r.space();
        if (r.bad || r.at != s.size()) out = Json{};
        if (ok) *ok = !r.bad && r.at == s.size();
        return out;
    }

    static std::string quote(const std::string &s) {
        std::string out = "\"";
        for (unsigned char c : s) {
            if (c == '"' || c == '\\') out += '\\', out += static_cast<char>(c);
            else if (c == '\n') out += "\\n";
            else if (c < 0x20) { char b[8]; std::snprintf(b, sizeof b, "\\u%04x", c); out += b; }
            else out += static_cast<char>(c);
        }
        return out + '"';
    }

private:
    static const Json &none() { static const Json n; return n; }

    struct Reader {
        const std::string &s;
        size_t at = 0;
        bool bad = false;

        void space() { while (at < s.size() && (s[at] == ' ' || s[at] == '\n' || s[at] == '\r' || s[at] == '\t')) ++at; }
        bool take(char c) { space(); if (at < s.size() && s[at] == c) { ++at; return true; } return false; }
        Json fail() { bad = true; return {}; }
        bool word(const char *w) {
            const std::string t(w);
            if (s.compare(at, t.size(), t) != 0) return false;
            at += t.size();
            return true;
        }

        Json value(int depth) {
            space();
            if (at >= s.size() || depth > 64) return fail();
            Json j;
            const char c = s[at];
            if (c == '{') {
                ++at;
                j.kind = Kind::Object;
                if (take('}')) return j;
                do {
                    space();
                    if (at >= s.size() || s[at] != '"') return fail();
                    std::string key = string();
                    if (bad || !take(':')) return fail();
                    j.fields.emplace_back(std::move(key), value(depth + 1));
                    if (bad) return {};
                } while (take(','));
                return take('}') ? j : fail();
            }
            if (c == '[') {
                ++at;
                j.kind = Kind::Array;
                if (take(']')) return j;
                do {
                    j.items.push_back(value(depth + 1));
                    if (bad) return {};
                } while (take(','));
                return take(']') ? j : fail();
            }
            if (c == '"') { j.kind = Kind::String; j.text = string(); return j; }
            if (word("true")) { j.kind = Kind::Bool; j.number = 1; return j; }
            if (word("false")) { j.kind = Kind::Bool; return j; }
            if (word("null")) return j;
            char *end = nullptr;
            j.number = std::strtod(s.c_str() + at, &end);
            if (end == s.c_str() + at) return fail();
            at = static_cast<size_t>(end - s.c_str());
            j.kind = Kind::Number;
            return j;
        }

        unsigned hex4() {
            unsigned v = 0;
            for (int n = 0; n < 4; ++n, ++at) {
                const char c = at < s.size() ? s[at] : 'x';
                v = v * 16 + static_cast<unsigned>(c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10
                                                   : c >= 'A' && c <= 'F' ? c - 'A' + 10 : (bad = true, 0));
            }
            return v;
        }

        std::string string() {
            std::string out;
            for (++at; at < s.size() && s[at] != '"';) {
                if (s[at] != '\\') { out += s[at++]; continue; }
                if (++at >= s.size()) break;
                const char c = s[at++];
                if (c == 'n') out += '\n';
                else if (c == 't') out += '\t';
                else if (c == 'r') out += '\r';
                else if (c == 'b' || c == 'f') out += ' ';
                else if (c == 'u') {
                    unsigned cp = hex4();
                    if (cp >= 0xD800 && cp < 0xDC00 && s.compare(at, 2, "\\u") == 0) {
                        at += 2;
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (hex4() - 0xDC00);
                    }
                    utf8(out, cp);
                } else out += c;
            }
            if (at >= s.size()) bad = true; else ++at;
            return out;
        }

        static void utf8(std::string &out, unsigned cp) {
            const auto b = [&out](unsigned v) { out += static_cast<char>(v); };
            if (cp < 0x80) b(cp);
            else if (cp < 0x800) b(0xC0 | cp >> 6), b(0x80 | (cp & 0x3F));
            else if (cp < 0x10000) b(0xE0 | cp >> 12), b(0x80 | (cp >> 6 & 0x3F)), b(0x80 | (cp & 0x3F));
            else b(0xF0 | cp >> 18), b(0x80 | (cp >> 12 & 0x3F)), b(0x80 | (cp >> 6 & 0x3F)), b(0x80 | (cp & 0x3F));
        }
    };
};

} // namespace dss
