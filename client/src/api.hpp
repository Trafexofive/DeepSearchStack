#pragma once
// Requests run on threads of their own. Their results come back as functions
// that the screen runs on its own thread, so nothing on screen needs a lock.

#include <sys/eventfd.h>
#include <unistd.h>

#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "http.hpp"
#include "model.hpp"

namespace dss {

class Inbox {
public:
    Inbox() : fd_(::eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)) {}
    ~Inbox() { ::close(fd_); }
    Inbox(const Inbox &) = delete;
    Inbox &operator=(const Inbox &) = delete;

    int fd() const { return fd_; }
    void post(std::function<void()> f) {
        { std::lock_guard<std::mutex> l(mu_); todo_.push_back(std::move(f)); }
        const uint64_t one = 1;
        (void)!::write(fd_, &one, sizeof one);
    }
    void run() {
        std::vector<std::function<void()>> now;
        { std::lock_guard<std::mutex> l(mu_); now.swap(todo_); }
        for (auto &f : now) f();
    }

private:
    int fd_;
    std::mutex mu_;
    std::vector<std::function<void()>> todo_;
};

class Api {
public:
    using Done = std::function<void(const Json &, const std::string &error)>;
    Http http;
    std::shared_ptr<Inbox> inbox = std::make_shared<Inbox>();

    void get(const std::string &path, Done done) const { call("GET", path, {}, std::move(done)); }
    void call(const std::string &method, const std::string &path, const std::string &body, Done done) const {
        std::thread([http = http, inbox = inbox, method, path, body, done = std::move(done)] {
            const Reply r = http.send(method, path, body, 60);
            bool ok = false;
            auto j = std::make_shared<Json>(Json::parse(r.body, &ok));
            inbox->post([done, j, error = why(r, *j, ok)] { done(*j, error); });
        }).detach();
    }

    // Empty when the request worked.
    static std::string why(const Reply &r, const Json &j, bool parsed) {
        if (r.status == 0) return r.error;
        if (r.ok()) return parsed ? r.error : "an answer that can't be read";
        const std::string detail = j["detail"].str(j["detail"].nth(0)["msg"].str());
        return detail.empty() ? "HTTP " + std::to_string(r.status) : detail;
    }

    static std::string ask_body(const std::string &query, bool deep, int parent, bool stream = true) {
        return "{\"query\":" + Json::quote(query) + ",\"mode\":\"" + (deep ? "deep" : "fast") + "\"" +
               (parent ? ",\"parent\":" + std::to_string(parent) : "") + ",\"stream\":" + (stream ? "true" : "false") + "}";
    }

    // Splits a stream of "data: {...}" lines into events.
    struct Lines {
        std::string buf;
        void feed(const std::string &piece, const std::function<void(const Json &)> &event) {
            buf += piece;
            size_t from = 0, nl;
            while ((nl = buf.find('\n', from)) != std::string::npos) {
                if (buf.compare(from, 5, "data:") == 0)
                    if (const Json j = Json::parse(buf.substr(from + 5, nl - from - 5))) event(j);
                from = nl + 1;
            }
            buf.erase(0, from);
        }
    };

    Stop ask(const std::string &body, std::function<void(const Json &)> event, std::function<void(const std::string &)> end) const {
        Stop stop = make_stop();
        std::thread([http = http, inbox = inbox, body, event = std::move(event), end = std::move(end), stop] {
            Lines lines;
            const Reply r = http.send("POST", "/api/ask", body, 90, stop, [&](const std::string &piece) {
                lines.feed(piece, [&](const Json &e) {
                    inbox->post([event, stop, e] { if (!stop->load()) event(e); });
                });
            });
            const std::string error = why(r, Json::parse(r.body), true);
            inbox->post([end, stop, error] { if (!stop->load()) end(error); });
        }).detach();
        return stop;
    }
};

} // namespace dss
