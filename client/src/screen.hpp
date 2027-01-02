#pragma once
// The whole terminal app is one scene: five tabs, a page reader and a few
// panels over them. screen.cpp decides, draw.cpp draws.

#include <map>
#include <string>
#include <vector>

#include "api.hpp"
#include "flow.hpp"
#include "inkcell/inkcell.hpp"
#include "inkcell/widgets/textinput/input.hpp"

namespace dss {

enum class Tab { Ask, Search, Library, Jobs, Health };
enum class Look { Margin, Ledger, Desk };
enum class Panel { None, Help, History, Work };

struct Settings {
    Look look = Look::Margin;
    int ink = 0;
    bool motion = true;
    static std::string path();
    static Settings load();
    void save() const;
};

class Screen : public inkcell::Scene {
public:
    explicit Screen(Api api, Settings set = {});

    // Engine hooks
    void draw(inkcell::Surface &s) const override;
    bool on_key(const inkcell::KeyEvent &k) override;
    bool on_mouse(const inkcell::KeyEvent &k) override;
    void on_tick(inkcell::Tick t) override;
    std::function<void()> quit = [] {};
    std::function<void()> wake = [] {}; // ask for a new frame

    // What the user can do
    void start();
    void ask(const std::string &question, int parent = 0);
    void stop();
    void search(const std::string &query);
    void library(const std::string &query);
    void crawl(const std::string &url);
    void go(Tab t);
    void open_answer(int id);
    void open_page(int id, const std::string &quote = {});
    void read_url(const std::string &url);

    // State, public so tests can look at it and set it
    Api api;
    Settings set;
    Tab tab = Tab::Ask;
    Panel panel = Panel::None;
    bool typing = true, deep = false;
    int follow = 0; // the answer the next question follows up on
    inkcell::widgets::InputState input[4];

    Answer now;
    std::vector<Past> past;
    Health health;

    std::string searched, found_note;
    std::vector<Hit> found;
    std::vector<Search> found_in;
    int found_ms = 0;
    bool finding = false;

    std::string filter;
    std::vector<Page> shelf;
    std::vector<Job> jobs;

    bool reading = false; // the page reader is open
    Page page;
    size_t quote_at = 0, quote_end = 0;

    int sel = 0;                                // selected sentence
    int row[5] = {0, 0, 0, 0, 0}, past_row = 0; // selected row of each list
    mutable int scroll = 0, page_scroll = 0;
    std::string toast;
    bool moving = false; // the app turns this on; without it every frame is the final one
    double clock = 0; // seconds since the epoch, for ages; tests pin it

private:
    struct Spot { inkcell::Rect area; int what, arg; };
    enum { kTab, kSentence, kRow, kInput, kSource };

    const Ink &ink() const { return inks()[static_cast<size_t>(set.ink) % inks().size()]; }
    bool typed(const inkcell::KeyEvent &k);
    void submit();
    void move(int by);
    void open_selected();
    void browse();
    void copy();
    void say(const std::string &what);
    void refresh();
    void show(const Page &p, const std::string &quote);
    const Source *chosen() const; // the source behind the selected sentence
    std::string link() const;     // the address the selection points at
    int rows() const;             // length of the list the keys move through

    // draw.cpp
    void header(inkcell::Surface &s) const;
    void footer(inkcell::Surface &s) const;
    int box(inkcell::Surface &s, inkcell::Rect r, const inkcell::widgets::InputState &in, const std::string &label,
            const std::string &hint, const std::string &right) const;
    void draw_ask(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_home(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_margin(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_ledger(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_desk(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_work(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_search(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_library(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_jobs(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_health(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_page(inkcell::Surface &s, inkcell::Rect r) const;
    void draw_help(inkcell::Surface &s) const;
    void draw_history(inkcell::Surface &s) const;
    std::vector<Line> prose(int w) const;
    std::vector<Line> source_list(int w) const;
    std::vector<Line> evidence(int sentence, int w, int most) const;
    std::vector<Piece> lit(const std::string &quote, const std::string &claim, Color bg) const;
    int print(inkcell::Surface &s, int x, int y, const Line &l, int dx = 0) const;
    int glide(float &shown, int target) const; // the row to draw while a scroll is on its way
    void soften(std::vector<Line> &lines, unsigned long long born) const;
    void spot(inkcell::Rect r, int what, int arg) const { spots_.push_back({r, what, arg}); }
    int list_top(int n, int height, int each, int at) const;

    Stop asking_;
    int job_wait_ = 0;
    int doomed_ = 0; // the page a second D removes
    double toast_until_ = 0;
    uint64_t ms_ = 0, asked_ms_ = 0;
    int past_at_ = -1;
    mutable std::vector<Spot> spots_;
    mutable bool follow_sel_ = false;
    mutable float scroll_shown_ = 0, page_shown_ = 0;
    mutable bool gliding_ = false;
};

} // namespace dss
