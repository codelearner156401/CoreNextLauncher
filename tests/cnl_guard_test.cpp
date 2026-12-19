// v2.0.12 UDP guard regression harness (Windows).
// Build:  g++ -std=c++17 -O2 -I src tests/cnl_guard_test.cpp -o build/cnl_guard_test.exe -lws2_32 -lpsapi
// Verifies: invalid SOCKET detection, non-blocking bind/send, the death packet
// path, the optimize packet path and a prompt stop().
#include <iostream>
#include <chrono>
#include <thread>
#include <string>
#include "cnl_guard.hpp"

using json = nlohmann::json;

int main() {
    cnl_guard::WsaInit wsa;
    int failures = 0;
    auto check = [&](const char* name, bool ok) {
        std::cout << (ok ? "  PASS  " : "  FAIL  ") << name << "\n";
        if (!ok) ++failures;
    };

    check("INVALID_SOCKET is detected", cnl_guard::invalid_socket(static_cast<cnl_guard::socket_handle>(INVALID_SOCKET)));
    cnl_guard::GuardContext guard;
    guard.token = cnl_guard::random_token();
    check("token is 16 hex chars", guard.token.size() == 16);
    guard.death_fd = cnl_guard::bind_ephemeral_udp(guard.death_port);
    check("death UDP socket bound", !cnl_guard::invalid_socket(guard.death_fd) && guard.death_port != 0);

    uint16_t optimize_port = 0;
    cnl_guard::socket_handle rx = cnl_guard::bind_ephemeral_udp(optimize_port);
    guard.optimize_port = optimize_port;
    check("optimize receiver bound", !cnl_guard::invalid_socket(rx) && guard.optimize_port != 0);

    // Force the memory monitor to consider our own process over the limit, so
    // the optimize UDP path runs without needing to launch Minecraft.
    guard.mem_limit_bytes = 1;
    guard.spawned_pid = GetCurrentProcessId();

    auto t0 = std::chrono::steady_clock::now();
    check("guard threads start", cnl_guard::start(&guard));

    const std::string death = json{{"action", "death"}, {"token", guard.token}}.dump();
    check("death UDP send succeeds", cnl_guard::send_udp(guard.death_port, death));

    bool got_optimize = false;
    json optimize_msg;
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(4);
    while (std::chrono::steady_clock::now() < deadline && !got_optimize) {
        char buffer[2048];
        sockaddr_in from{};
        socklen_t from_len = sizeof(from);
        const int n = static_cast<int>(recvfrom(rx, buffer, sizeof(buffer), 0,
                                                reinterpret_cast<sockaddr*>(&from), &from_len));
        if (n > 0) {
            try {
                optimize_msg = json::parse(std::string(buffer, static_cast<size_t>(n)));
                got_optimize = optimize_msg.value("action", "") == "optimize";
            } catch (...) {
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    check("optimize packet arrives while guard is non-blocking", got_optimize);
    check("optimize packet carries the token", got_optimize && optimize_msg.value("token", "") == guard.token);

    auto stop_start = std::chrono::steady_clock::now();
    cnl_guard::stop(&guard);
    auto stop_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - stop_start).count();
    std::cout << "  guard stop took " << stop_ms << " ms\n";
    check("stop() joins promptly (< 1500 ms)", stop_ms < 1500);
    check("guard ran at least one poll", std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - t0).count() >= 500);

    cnl_guard::close_socket(rx);
    if (failures) {
        std::cout << failures << " FAILED\n";
        return 1;
    }
    std::cout << "ALL GUARD CHECKS PASSED\n";
    return 0;
}
