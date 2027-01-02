#pragma once
// A small HTTP/1.1 client: one request per connection, and a body that can be
// read while it arrives. The stack listens on this machine, so there is no TLS;
// reach a stack elsewhere through WireGuard or an SSH tunnel.

#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <memory>
#include <string>

namespace dss {

struct Address {
    std::string host = "127.0.0.1", port = "8083", base;

    static Address parse(std::string url) {
        Address a;
        if (url.rfind("http://", 0) == 0) url = url.substr(7);
        const size_t slash = url.find('/');
        if (slash != std::string::npos) a.base = url.substr(slash), url.resize(slash);
        while (!a.base.empty() && a.base.back() == '/') a.base.pop_back();
        const size_t colon = url.rfind(':');
        a.host = url.substr(0, colon);
        a.port = colon == std::string::npos ? "80" : url.substr(colon + 1);
        return a;
    }
};

struct Reply {
    int status = 0;     // 0 = no connection
    std::string body;   // empty when the body went to on_data
    std::string error;
    bool ok() const { return status >= 200 && status < 300; }
};

using Stop = std::shared_ptr<std::atomic<bool>>;
inline Stop make_stop() { return std::make_shared<std::atomic<bool>>(false); }

class Http {
public:
    Address at;
    std::string token;

    // on_data gets the body piece by piece (only when the status is 2xx).
    // `quiet_s`: give up when nothing arrives for this long.
    Reply send(const std::string &method, const std::string &path, const std::string &body = {}, int quiet_s = 40,
               const Stop &stop = nullptr, const std::function<void(const std::string &)> &on_data = nullptr) const {
        Reply r;
        const int fd = connect_to(r.error);
        if (fd < 0) return r;
        std::string head = method + " " + at.base + path + " HTTP/1.1\r\nHost: " + at.host + "\r\nConnection: close\r\nAccept: */*\r\n";
        if (!token.empty()) head += "Authorization: Bearer " + token + "\r\n";
        if (!body.empty()) head += "Content-Type: application/json\r\nContent-Length: " + std::to_string(body.size()) + "\r\n";
        Wire w{fd, quiet_s, stop, {}};
        if (w.write(head + "\r\n" + body)) exchange(w, r, on_data);
        if (w.stopped()) r.error = "stopped";
        else if (r.status == 0 && r.error.empty()) r.error = "the connection closed early";
        ::close(fd);
        return r;
    }

private:
    struct Wire {
        int fd;
        int quiet_s;
        Stop stop;
        std::string buf;

        bool stopped() const { return stop && stop->load(); }

        bool write(const std::string &s) {
            for (size_t n = 0; n < s.size();) {
                const ssize_t k = ::send(fd, s.data() + n, s.size() - n, MSG_NOSIGNAL);
                if (k < 0 && errno == EINTR) continue;
                if (k <= 0) return false;
                n += static_cast<size_t>(k);
            }
            return true;
        }
        // Appends what has arrived to buf. False at the end, on an error, on stop and after too long a silence.
        bool more() {
            const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(quiet_s);
            while (!stopped() && std::chrono::steady_clock::now() < until) {
                pollfd p{fd, POLLIN, 0};
                if (::poll(&p, 1, 100) <= 0) continue;
                char b[16384];
                const ssize_t k = ::recv(fd, b, sizeof b, 0);
                if (k < 0 && errno == EINTR) continue;
                if (k <= 0) return false;
                buf.append(b, static_cast<size_t>(k));
                return true;
            }
            return false;
        }
        bool line(std::string &out) {
            size_t n;
            while ((n = buf.find("\r\n")) == std::string::npos)
                if (buf.size() > 65536 || !more()) return false;
            out = buf.substr(0, n);
            buf.erase(0, n + 2);
            return true;
        }
    };

    int connect_to(std::string &error) const {
        addrinfo hints{}, *list = nullptr;
        hints.ai_socktype = SOCK_STREAM;
        if (::getaddrinfo(at.host.c_str(), at.port.c_str(), &hints, &list) != 0) {
            error = "can't find " + at.host;
            return -1;
        }
        int fd = -1;
        for (addrinfo *a = list; a; a = a->ai_next) {
            fd = ::socket(a->ai_family, a->ai_socktype | SOCK_CLOEXEC, a->ai_protocol);
            if (fd < 0) continue;
            timeval t{4, 0};
            ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &t, sizeof t); // also limits connect()
            if (::connect(fd, a->ai_addr, a->ai_addrlen) == 0) break;
            ::close(fd);
            fd = -1;
        }
        ::freeaddrinfo(list);
        if (fd < 0) error = "nothing answers at " + at.host + ":" + at.port;
        return fd;
    }

    static void exchange(Wire &w, Reply &r, const std::function<void(const std::string &)> &on_data) {
        std::string line;
        if (!w.line(line) || line.size() < 12) return;
        const int status = std::atoi(line.c_str() + 9);
        bool chunked = false;
        long long length = -1;
        for (;;) {
            if (!w.line(line)) return;
            if (line.empty()) break;
            for (char &c : line) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c + 32);
            if (line.rfind("transfer-encoding:", 0) == 0) chunked = line.find("chunked") != std::string::npos;
            if (line.rfind("content-length:", 0) == 0) length = std::atoll(line.c_str() + 15);
        }
        r.status = status;
        const auto give = [&](std::string s) {
            if (s.empty()) return;
            if (on_data && r.ok()) on_data(s); else r.body += s;
        };
        if (chunked) {
            while (w.line(line)) {
                const size_t n = std::strtoul(line.c_str(), nullptr, 16);
                if (n == 0) return;
                while (w.buf.size() < n + 2)
                    if (!w.more()) { r.error = "the answer was cut off"; return; }
                give(w.buf.substr(0, n));
                w.buf.erase(0, n + 2);
            }
            r.error = "the answer was cut off";
            return;
        }
        long long got = 0;
        do {
            got += static_cast<long long>(w.buf.size());
            give(std::move(w.buf));
            w.buf.clear();
            if (length >= 0 && got >= length) return;
        } while (w.more());
        if (length >= 0 && got < length) r.error = "the answer was cut off";
    }
};

inline std::string url_encode(const std::string &s) {
    std::string out;
    for (unsigned char c : s) {
        if (std::isalnum(c) || std::strchr("-_.~", c)) out += static_cast<char>(c);
        else { char b[4]; std::snprintf(b, sizeof b, "%%%02X", c); out += b; }
    }
    return out;
}

} // namespace dss
