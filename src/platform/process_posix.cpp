#include "process.hpp"

#ifndef _WIN32

#include <cerrno>
#include <cstdint>
#include <filesystem>
#include <spawn.h>
#include <string>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

extern char** environ;

namespace cnl_platform {

int spawn_and_wait(const std::vector<std::string>& argv,
                   const std::filesystem::path& cwd,
                   const std::function<void(void*)>& on_started) {
    if (argv.empty()) return -1;

    // posix_spawnp takes a mutable argv array. std::string storage lives until
    // this function returns, after the blocking wait.
    std::vector<char*> args;
    args.reserve(argv.size() + 1);
    for (const auto& arg : argv) args.push_back(const_cast<char*>(arg.c_str()));
    args.push_back(nullptr);

    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_t* actions_ptr = nullptr;
#if defined(CNL_HAVE_POSIX_SPAWN_CHDIR)
    if (!cwd.empty()) {
        std::error_code ec;
        const std::filesystem::path absolute = std::filesystem::absolute(cwd, ec);
        const std::string cwd_utf8 = (ec ? cwd : absolute).string();
        if (posix_spawn_file_actions_init(&actions) != 0) return -1;
        actions_ptr = &actions;
        const int add_rc = posix_spawn_file_actions_addchdir_np(actions_ptr, cwd_utf8.c_str());
        if (add_rc != 0) {
            posix_spawn_file_actions_destroy(actions_ptr);
            return -1;
        }
    }
#else
    // CMake checks for this symbol on Linux/macOS. Refuse rather than silently
    // launching in the wrong working directory (which breaks saves and assets).
    if (!cwd.empty()) return -1;
#endif

    posix_spawnattr_t attr;
    posix_spawnattr_t* attr_ptr = nullptr;
    // No POSIX_SPAWN_SETPGROUP here: the Java child should share the launcher
    // core's process group. CoreClient starts the core in its own session on
    // POSIX, so stopping the core can kill the whole core+JVM group.
    (void)attr;
    (void)attr_ptr;

    pid_t pid = 0;
    const int spawn_rc = posix_spawnp(
        &pid, argv.front().c_str(), actions_ptr, attr_ptr, args.data(), environ);
    if (actions_ptr != nullptr) posix_spawn_file_actions_destroy(actions_ptr);
    if (spawn_rc != 0) return -1;

    if (on_started) {
        try {
            on_started(&pid);
        } catch (...) {
            // Never let a platform hook abort a launched game.
        }
    }

    int status = 0;
    pid_t waited = 0;
    do {
        waited = waitpid(pid, &status, 0);
    } while (waited < 0 && errno == EINTR);
    if (waited < 0) return -1;
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return -1;
}

}  // namespace cnl_platform

#endif  // !_WIN32
