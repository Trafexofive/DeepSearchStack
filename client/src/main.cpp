// dss: a terminal client for DeepSearchStack.

#include <unistd.h>

#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>

#include "cli.hpp"
#include "screen.hpp"

static const char *const kUsage =
    "dss                      open the screen\n"
    "dss ask [--deep] WORDS   answer with sources, every sentence checked\n"
    "dss search WORDS         ranked results, no model\n"
    "dss read URL             one page as markdown\n"
    "dss library [WORDS]      saved pages, or the best passages for WORDS\n"
    "dss crawl URL            read a page and the pages below it\n"
    "dss health               is every part working\n"
    "\n"
    "--json         print the API's own answer\n"
    "--url ADDRESS  where the stack is (DSS_URL, default http://127.0.0.1:8083)\n"
    "DSS_TOKEN      the token, when the stack asks for one\n";

int main(int argc, char **argv) {
    dss::Order order;
    const char *at = std::getenv("DSS_URL"), *token = std::getenv("DSS_TOKEN");
    std::string url = at && *at ? at : "http://127.0.0.1:8083";
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        if (a == "-h" || a == "--help" || (order.verb.empty() && a == "help")) { std::cout << kUsage; return 0; }
        if (a == "--version") { std::cout << "dss 2.0.0\n"; return 0; }
        if (a == "--json") order.json = true;
        else if (a == "--deep") order.deep = true;
        else if (a == "--url" && i + 1 < argc) url = argv[++i];
        else if (order.verb.empty()) order.verb = a;
        else order.text += (order.text.empty() ? "" : " ") + a;
    }
    bool known = order.verb.empty();
    for (const char *v : {"ask", "search", "read", "library", "crawl", "health"}) known = known || order.verb == v;
    const bool bare = order.verb == "library" || order.verb == "health" || order.verb.empty();
    if (!known || (!bare && order.text.empty())) { std::cerr << kUsage; return 2; }
    if (url.rfind("https://", 0) == 0) { std::cerr << "dss: only http:// addresses; use a tunnel for a stack on another machine\n"; return 2; }

    dss::Http http;
    http.at = dss::Address::parse(url);
    http.token = token ? token : "";
    if (!order.verb.empty()) return dss::run(http, order);
    if (!::isatty(STDIN_FILENO) || !::isatty(STDOUT_FILENO)) { std::cerr << kUsage; return 2; }

    dss::Api api;
    api.http = http;
    inkcell::App app;
    auto screen = std::make_unique<dss::Screen>(api, dss::Settings::load());
    dss::Screen *s = screen.get();
    inkcell::Engine &engine = app.engine();
    s->quit = [&engine] { engine.quit(); };
    s->wake = [&engine] { engine.clock().mark(); };
    engine.add("main", std::move(screen));
    engine.skip_idle_draw().input_poll_ms(16).wake_fd(api.inbox->fd()).on_wake([inbox = api.inbox] { inbox->run(); });
    s->moving = true;
    s->start();
    const int code = app.run();
    std::cout.flush();
    std::_Exit(code); // requests may still be running on their own threads
}
