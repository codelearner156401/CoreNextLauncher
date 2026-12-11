#pragma once
// v2.0.11 模块四: UDP 守护 (4.3 内存监控 / 4.4 极限死亡监听)
// 动态端口 + 随机 16 位 Token + javaw 内存监控 + 死亡包监听, 全部跑在后台
// 线程里, 游戏启动主流程零阻塞。Windows 独享进程监控; POSIX 只保留 UDP 部分。

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cwctype>
#include <random>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"
#include "common.hpp"

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <tlhelp32.h>
#include <psapi.h>
#else
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace cnl_guard {

struct WsaInit {
    WsaInit() {
#ifdef _WIN32
        WSADATA wsa{};
        ::WSAStartup(MAKEWORD(2, 2), &wsa);
#endif
    }
    ~WsaInit() {
#ifdef _WIN32
        ::WSACleanup();
#endif
    }
};

inline std::string random_token(size_t hex_chars = 16) {
    std::random_device rd;
    std::mt19937_64 gen(
        rd() ^ static_cast<uint64_t>(
                   std::chrono::steady_clock::now().time_since_epoch().count()));
    std::uniform_int_distribution<int> dist(0, 15);
    static const char* digits = "0123456789abcdef";
    std::string out;
    out.reserve(hex_chars);
    for (size_t i = 0; i < hex_chars; ++i) out.push_back(digits[dist(gen)]);
    return out;
}

#ifdef _WIN32
using socket_handle = SOCKET;
#else
using socket_handle = int;
#endif

inline void close_socket(socket_handle fd) {
    if (fd < 0) return;
#ifdef _WIN32
    closesocket(fd);
#else
    close(fd);
#endif
}

// 绑定 127.0.0.1:0 并取回系统分配的空闲端口。调用方决定保留还是关闭这个
// socket: 死亡监听必须保留, Java 侧的端口拿到手后即可关闭。
inline socket_handle bind_ephemeral_udp(uint16_t& port) {
    socket_handle fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return -1;
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    if (bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
        close_socket(fd);
        return -1;
    }
    socklen_t len = sizeof(addr);
    if (getsockname(fd, reinterpret_cast<sockaddr*>(&addr), &len) != 0) {
        close_socket(fd);
        return -1;
    }
    port = ntohs(addr.sin_port);
    return fd;
}

inline int64_t now_ms() {
    return static_cast<int64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

// 把游戏进程挂进一个 KILL_ON_JOB_CLOSE 的 Job：mc_core 无论正常退出还是被
// 启动器 kill, 最后一个 Job 句柄关闭时 Windows 都会连坐终止 javaw 子进程。
// 没有它, 停止游戏只会杀死内核进程, javaw 会变成孤儿继续跑 (还会锁着存档,
// 让时光机回滚不安全)。
struct JobGuard {
#ifdef _WIN32
    HANDLE job = nullptr;
    JobGuard() {
        job = CreateJobObjectW(nullptr, nullptr);
        if (job) {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            SetInformationJobObject(
                job, JobObjectExtendedLimitInformation, &info, sizeof(info));
        }
    }
    ~JobGuard() {
        if (job) CloseHandle(job);
    }
    JobGuard(const JobGuard&) = delete;
    JobGuard& operator=(const JobGuard&) = delete;
    bool attach(DWORD pid) const {
        if (!job || pid == 0) return false;
        HANDLE h = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, FALSE, pid);
        if (h == nullptr) return false;
        const BOOL ok = AssignProcessToJobObject(job, h);
        CloseHandle(h);
        return ok != 0;
    }
#else
    bool attach(uint32_t) const { return false; }
#endif
};

struct GuardContext {
    std::string token;
    uint16_t optimize_port = 0;  // Java Mod 在这里监听 optimize 指令
    uint16_t death_port = 0;     // C++ 在这里监听死亡上报
    socket_handle death_fd = -1;
    size_t mem_limit_bytes = 0;
    std::atomic<bool> stop{false};
    std::atomic<int64_t> last_optimize_at{0};
    std::atomic<int64_t> last_death_at{0};
    std::thread monitor_thread;
    std::thread listener_thread;
    JobGuard job;
#ifdef _WIN32
    DWORD spawned_pid = 0;
#endif
};

inline bool send_udp(uint16_t port, const std::string& payload) {
    socket_handle fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return false;
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = htons(port);
    const int rc = static_cast<int>(
        sendto(fd, payload.data(), static_cast<int>(payload.size()), 0,
               reinterpret_cast<sockaddr*>(&addr), sizeof(addr)));
    close_socket(fd);
    return rc == static_cast<int>(payload.size());
}

#ifdef _WIN32
inline bool process_alive(DWORD pid) {
    if (pid == 0) return false;
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (h == nullptr) return false;
    DWORD code = STILL_ACTIVE;
    GetExitCodeProcess(h, &code);
    CloseHandle(h);
    return code == STILL_ACTIVE;
}

// JDK 9+ 的 java/javaw.exe 会把真正的 JVM 作为子进程拉起, 所以内存必须看
// 子进程而不是被 CreateProcess 直接创建的那个父进程。
inline DWORD find_jvm_child(DWORD parent) {
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) return 0;
    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof(pe);
    DWORD found = 0;
    if (Process32FirstW(snap, &pe)) {
        do {
            if (pe.th32ParentProcessID != parent) continue;
            std::wstring name(pe.szExeFile);
            std::string lower;
            lower.reserve(name.size());
            for (wchar_t ch : name) lower.push_back(static_cast<char>(::towlower(ch)));
            if (lower.find("java") != std::string::npos) {
                found = pe.th32ProcessID;
                break;
            }
        } while (Process32NextW(snap, &pe));
    }
    CloseHandle(snap);
    return found;
}

inline size_t query_working_set(DWORD pid) {
    HANDLE h = OpenProcess(PROCESS_QUERY_INFORMATION, FALSE, pid);
    if (h == nullptr) h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (h == nullptr) return 0;
    PROCESS_MEMORY_COUNTERS pmc{};
    pmc.cb = sizeof(pmc);
    size_t ws = 0;
    if (K32GetProcessMemoryInfo(h, &pmc, sizeof(pmc))) {
        ws = static_cast<size_t>(pmc.WorkingSetSize);
    }
    CloseHandle(h);
    return ws;
}
#endif

inline void monitor_loop(GuardContext* ctx) {
#ifdef _WIN32
    DWORD child = 0;
    int polls = 0;
    while (!ctx->stop.load()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(2000));
        if (ctx->stop.load()) break;
        // 每 20 秒重新定位一次 JVM 子进程, 其余轮次直接复用。
        if (++polls % 10 == 1 || child == 0 || !process_alive(child)) {
            child = find_jvm_child(ctx->spawned_pid);
            if (child == 0 && process_alive(ctx->spawned_pid)) child = ctx->spawned_pid;
        }
        if (child == 0) continue;
        const size_t ws = query_working_set(child);
        if (ws == 0) continue;
        if (ctx->mem_limit_bytes > 0 && ws >= ctx->mem_limit_bytes) {
            const int64_t now = now_ms();
            // 30 秒节流: 每半分钟最多下发一次, 不给游戏刷包。
            if (now - ctx->last_optimize_at.load() >= 30000) {
                ctx->last_optimize_at.store(now);
                json msg = {
                    {"action", "optimize"},
                    {"token", ctx->token},
                    {"memory_mb", ws / (1024 * 1024)},
                };
                send_udp(ctx->optimize_port, msg.dump());
                event::emit({
                    {"type", "cnl_optimize"},
                    {"memory_mb", ws / (1024 * 1024)},
                    {"limit_mb", ctx->mem_limit_bytes / (1024 * 1024)},
                });
            }
        }
    }
#else
    (void)ctx;
#endif
}

inline void listener_loop(GuardContext* ctx) {
    const socket_handle fd = ctx->death_fd;
    if (fd < 0) return;
    std::vector<char> buffer(2048);
    while (!ctx->stop.load()) {
        sockaddr_in from{};
        socklen_t from_len = sizeof(from);
        const int n = static_cast<int>(
            recvfrom(fd, buffer.data(), static_cast<int>(buffer.size()), 0,
                     reinterpret_cast<sockaddr*>(&from), &from_len));
        if (n <= 0) {
            if (ctx->stop.load()) break;
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            continue;
        }
        try {
            json msg = json::parse(std::string(buffer.data(), static_cast<size_t>(n)));
            if (msg.value("action", "") == "death" && msg.value("token", "") == ctx->token) {
                const int64_t now = now_ms();
                // 15 秒节流, 一次死亡只上报一次。
                if (now - ctx->last_death_at.load() >= 15000) {
                    ctx->last_death_at.store(now);
                    event::emit({{"type", "cnl_death"}, {"reason", "hardcore"}});
                }
            }
        } catch (...) {
            // 忽略无法解析的 UDP 噪声包。
        }
    }
}

inline void start(GuardContext* ctx) {
    if (ctx->death_fd >= 0) ctx->listener_thread = std::thread(listener_loop, ctx);
    ctx->monitor_thread = std::thread(monitor_loop, ctx);
}

inline void stop(GuardContext* ctx) {
    ctx->stop.store(true);
    // 关闭 socket 会立刻唤醒另一线程里阻塞的 recvfrom (Windows 标准做法)。
    close_socket(ctx->death_fd);
    ctx->death_fd = -1;
    if (ctx->listener_thread.joinable()) ctx->listener_thread.join();
    if (ctx->monitor_thread.joinable()) ctx->monitor_thread.join();
}

}  // namespace cnl_guard
