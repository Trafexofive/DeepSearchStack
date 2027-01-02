#pragma once
#include <string>

#include "api.hpp"

namespace dss {

struct Order {
    std::string verb, text; // ask, search, read, library, crawl, health; empty = the screen
    bool json = false, deep = false;
};

int run(const Http &http, const Order &o); // returns the exit code

} // namespace dss
